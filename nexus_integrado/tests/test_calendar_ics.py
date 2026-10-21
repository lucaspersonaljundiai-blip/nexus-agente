"""Verificações de importação offline do ICS fictício enviado no projeto."""
from pathlib import Path
from datetime import datetime, timedelta, timezone
from dataclasses import replace
from zoneinfo import ZoneInfo
import unittest

from nexus_adaptacao.calendar_ics import CalendarImportError, import_ics_busy_events
from nexus_adaptacao.rules import Slot, Practitioner, ServiceProfile
from nexus_adaptacao.workflow import Booking, ClientPreference, SimulatedAgenda

ICS = (Path(__file__).parent / 'fixture_agenda_nexus_teste.ics').read_text()
TZ = ZoneInfo('America/Sao_Paulo')
NOW = datetime(2026, 10, 20, 8, tzinfo=TZ)


def make_engine(blockers):
    service = ServiceProfile('consulta', 'medicina', 60)
    professional = Practitioner('clinico', frozenset({'medicina'}))
    s = lambda name, day, hour: Slot(name,'consulta','clinico','clinica', datetime(2026,10,day,hour,tzinfo=TZ),datetime(2026,10,day,hour+1,tzinfo=TZ))
    slots = [s('22-9',22,9), s('22-10',22,10),s('22-11',22,11),s('29-14',29,14),s('30-14',30,14)]
    patients = [ClientPreference('A', 'consulta', True)]
    return SimulatedAgenda([service],[professional],slots, patients,[Booking('a','A','consulta','30-14')],external_blockers=blockers)


class ICSImportTests(unittest.TestCase):
    def test_01_three_real_fixture_events_and_timezone(self):
        items = import_ics_busy_events(ICS,professional_id='clinico',unit_id='clinica')
        self.assertEqual(len(items),3)
        starts = [x.start.astimezone(TZ).strftime('%d/%m %H:%M') for x in items]
        self.assertEqual(starts,['22/10 09:00','22/10 10:00','29/10 14:00'])

    def test_02_external_busy_times_not_offered(self):
        items = import_ics_busy_events(ICS,professional_id='clinico',unit_id='clinica')
        agenda = make_engine(items)
        self.assertEqual([s.slot_id for s in agenda.available_for('A',now=NOW)],['22-11'])
        offer = agenda.create_offer('A',now=NOW)
        self.assertEqual(offer.option_ids,('22-11',))
        self.assertEqual(agenda.respond(offer.offer_id,'22-11',now=NOW).status,'confirmed')
        self.assertEqual(agenda.bookings['a'].slot_id,'22-11')
        self.assertEqual(agenda.active_count(),1)

    def test_03_new_external_block_after_offer_invalidates_confirmation(self):
        agenda = make_engine([])
        offer = agenda.create_offer('A',now=NOW)
        self.assertIn('22-11',offer.option_ids)
        busy = import_ics_busy_events(ICS,professional_id='clinico',unit_id='clinica')
        extra = replace(busy[0],appointment_id='extra',start=datetime(2026,10,22,11,tzinfo=TZ),end=datetime(2026,10,22,12,tzinfo=TZ))
        agenda.replace_external_blockers([extra],now=NOW)
        self.assertEqual(agenda.respond(offer.offer_id,'22-11',now=NOW).reason,'vaga_indisponivel_ao_confirmar')
        self.assertEqual(agenda.bookings['a'].slot_id,'30-14')

    def test_04_opaque_only(self):
        ics = ICS.replace('TRANSP:OPAQUE','TRANSP:TRANSPARENT',1)
        self.assertEqual(len(import_ics_busy_events(ics,professional_id='clinico',unit_id='clinica')),2)

    def test_05_cancelled_ignored(self):
        ics = ICS.replace('STATUS:CONFIRMED','STATUS:CANCELLED',1)
        self.assertEqual(len(import_ics_busy_events(ics,professional_id='clinico',unit_id='clinica')),2)

    def test_06_recurring_fail_closed(self):
        ics=ICS.replace('END:VEVENT','RRULE:FREQ=DAILY\nEND:VEVENT',1)
        with self.assertRaises(CalendarImportError):
            import_ics_busy_events(ics,professional_id='clinico',unit_id='clinica')

    def test_07_malformed_or_missing_end_refused(self):
        ics=ICS.replace('DTEND:20261022T130000Z','DTEND:20261022T110000Z')
        with self.assertRaises(CalendarImportError):
            import_ics_busy_events(ics,professional_id='clinico',unit_id='clinica')

    def test_08_all_day_blocks_whole_day(self):
        ics = 'BEGIN:VCALENDAR\nBEGIN:VEVENT\nUID:1\nDTSTART;VALUE=DATE:20261022\nDTEND;VALUE=DATE:20261023\nEND:VEVENT\nEND:VCALENDAR'
        busy = import_ics_busy_events(ics,professional_id='clinico',unit_id='clinica')
        agenda = make_engine(busy)
        self.assertEqual([s.slot_id for s in agenda.available_for('A',now=NOW)],['29-14'])

    def test_09_tzid_and_folded_line(self):
        ics = 'BEGIN:VCALENDAR\nBEGIN:VEVENT\nUID:abc\nDTSTART;TZID=America/Sao_Paulo:20261022T090000\nDTEND;TZID=America/Sao_Paulo:20261022T100000\nSUMMARY:Very \n long title\nEND:VEVENT\nEND:VCALENDAR'
        busy = import_ics_busy_events(ics,professional_id='clinico',unit_id='clinica')
        self.assertEqual(busy[0].start.astimezone(TZ).hour,9)
        self.assertNotIn('Very',str(busy[0]))

    def test_10_duplicate_vevent_is_idempotent(self):
        event = ICS.split('BEGIN:VEVENT')[1].split('END:VEVENT')[0]
        ics=ICS.replace('END:VCALENDAR','BEGIN:VEVENT'+event+'END:VEVENT\nEND:VCALENDAR')
        self.assertEqual(len(import_ics_busy_events(ics,professional_id='clinico',unit_id='clinica')),3)

    def test_11_unknown_timezone_fails(self):
        ics='BEGIN:VCALENDAR\nBEGIN:VEVENT\nUID:test\nDTSTART;TZID=Imaginary/Zone:20261022T090000\nDTEND;TZID=Imaginary/Zone:20261022T100000\nEND:VEVENT\nEND:VCALENDAR'
        with self.assertRaises(CalendarImportError):
            import_ics_busy_events(ics,professional_id='clinico',unit_id='clinica')

    def test_12_unknown_professional_id_fails(self):
        busy=import_ics_busy_events(ICS,professional_id='outra',unit_id='clinica')
        with self.assertRaises(ValueError):
            make_engine(busy)

    def test_13_ambiguous_dst_hour_fails_closed(self):
        ics = 'BEGIN:VCALENDAR\nBEGIN:VEVENT\nUID:1\nDTSTART;TZID=America/New_York:20261101T013000\nDTEND;TZID=America/New_York:20261101T023000\nEND:VEVENT\nEND:VCALENDAR'
        with self.assertRaises(CalendarImportError):
            import_ics_busy_events(ics,professional_id='clinico',unit_id='clinica')

    def test_14_missing_timed_end_fails(self):
        ics = ICS.replace('DTEND:20261022T130000Z\n', '', 1)
        with self.assertRaises(CalendarImportError):
            import_ics_busy_events(ics,professional_id='clinico',unit_id='clinica')

    def test_15_duplicate_uid_different_time_rejected(self):
        ev = ICS.split('BEGIN:VEVENT')[1].split('END:VEVENT')[0]
        modified = ev.replace('DTSTART:20261022T120000Z','DTSTART:20261022T140000Z').replace('DTEND:20261022T130000Z','DTEND:20261022T150000Z')
        ics = ICS.replace('END:VCALENDAR','BEGIN:VEVENT'+modified+'END:VEVENT\nEND:VCALENDAR')
        with self.assertRaises(CalendarImportError):
            import_ics_busy_events(ics,professional_id='clinico',unit_id='clinica')

    def test_16_empty_calendar_does_not_invent_slots(self):
        self.assertEqual(import_ics_busy_events('BEGIN:VCALENDAR\nEND:VCALENDAR',professional_id='clinico',unit_id='clinica'),())

if __name__=='__main__':
    unittest.main()
