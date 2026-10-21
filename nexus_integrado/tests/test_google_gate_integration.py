"""End-to-end local scheduling using the existing OAuth reader (all fake)."""
import tempfile
import unittest
from datetime import timedelta, datetime
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlsplit, unquote

from test_google_flow import scenario, NOW, event
from nexus_adaptacao.durable_agenda import DurableAgenda
from nexus_adaptacao.integrated_google import make_historical_scope_reader
from nexus_adaptacao.google_gate import CalendarScope, make_scheduling_refresh
from nexus_adaptacao.google_readonly import CalendarReadOnlyError
from nexus_adaptacao.scheduling_service import SchedulingService
from nexus_adaptacao.integrity import LocalIntegrityError
from nexus_google_v09 import READ_SCOPES


class FakeId:
    role='operator'
    clinic_id='test-clinic'


class EndToEndGoogleGate(unittest.TestCase):
    def setUp(self):
        self.d=tempfile.TemporaryDirectory();self.addCleanup(self.d.cleanup)
        self.db=Path(self.d.name)/'agenda.sqlite'
        DurableAgenda.create(self.db,'test-clinic',scenario([]))
        self.events=[]
        self.pages=[]
        self.paths=[]
        self.creds=[]
        self.scope=CalendarScope('nexus-tests@group.calendar.google.com','p','u')
        def getcreds(**kwargs):
            self.creds.append(kwargs)
            return SimpleNamespace(scopes=READ_SCOPES,token='FAKE_ONLY')
        def loader(url, headers):
            self.paths.append((url,headers))
            if self.pages:
                return self.pages.pop(0)
            return {'items':list(self.events)}
        self.reader=make_historical_scope_reader(state_dir=self.d.name,
            credential_provider=getcreds,page_loader=loader)
        self.service=SchedulingService(self.db,make_scheduling_refresh([self.scope],self.reader))
        self.user=FakeId()

    def api(self,action,body):
        return self.service.execute(self.user,action,body,now=NOW)

    def test_01_refresh_on_begin(self):
        menu=self.api('begin',{'patient':'paciente-ficticio'})
        self.assertEqual(len(menu['options']),3)
        self.assertTrue(self.creds)
        self.assertTrue(all(c.get('interactive') is False for c in self.creds))
        self.assertEqual(self.paths[0][1]['Authorization'],'Bearer FAKE_ONLY')
        self.assertEqual(urlsplit(self.paths[0][0]).scheme,'https')

    def test_02_external_calendar_edit_invalidates_clicked_option(self):
        offer=self.api('options',{'patient':'paciente-ficticio','time':'10:00'})
        self.assertEqual(offer['options'][0]['id'],'10h')
        self.events=[event('external-change',10)]
        reply=self.api('click',{'patient':'paciente-ficticio',
                                'offer_id':offer['offer_id'],'option_id':'10h'})
        self.assertEqual(reply['status'],'rejected')
        a=DurableAgenda.open(self.db,'test-clinic')
        with a.lock: self.assertEqual(a.bookings['reserva'].slot_id,'original')

    def test_03_newly_busy_slot_never_appears_in_menu(self):
        self.events=[event('already-occupied',9)]
        menu=self.api('options',{'patient':'paciente-ficticio','day':'2026-10-22'})
        self.assertEqual({x['id'] for x in menu['options']},{'10h','11h'})

    def test_04_incomplete_google_page_rolls_back(self):
        self.pages=[{'items':[], 'nextPageToken':'more'}, {}]
        with self.assertRaises(CalendarReadOnlyError):
            self.api('options',{'patient':'paciente-ficticio','time':'10:00'})
        a=DurableAgenda.open(self.db,'test-clinic')
        with a.lock:self.assertFalse(a.external_blockers)

    def test_05_too_short_google_horizon_blocks_all_new_offers(self):
        short=make_historical_scope_reader(state_dir=self.d.name,lookahead_days=1,
            credential_provider=lambda **kw:SimpleNamespace(scopes=READ_SCOPES,token='fake'),
            page_loader=lambda *a:{'items':[]})
        service=SchedulingService(self.db,make_scheduling_refresh([self.scope],short))
        with self.assertRaises(CalendarReadOnlyError):
            service.execute(self.user,'options',{'patient':'paciente-ficticio','time':'10:00'},now=NOW)

    def test_06_never_upload_token_to_response(self):
        result=repr(self.api('begin',{'patient':'paciente-ficticio'}))
        self.assertNotIn('FAKE_ONLY',result)

    def test_07_read_uses_only_calendar_given_by_scope(self):
        self.api('begin',{'patient':'paciente-ficticio'})
        self.assertIn('nexus-tests%40group.calendar.google.com',self.paths[0][0])
        self.assertNotIn('/calendars/primary/',self.paths[0][0])

    def test_08_reject_write_permission(self):
        bad=make_historical_scope_reader(state_dir=self.d.name,
            credential_provider=lambda **kw:SimpleNamespace(scopes=['https://www.googleapis.com/auth/calendar'],token='fake'),
            page_loader=lambda *a:{'items':[]})
        service=SchedulingService(self.db,make_scheduling_refresh([self.scope],bad))
        with self.assertRaises(CalendarReadOnlyError):
            service.execute(self.user,'begin',{'patient':'paciente-ficticio'},now=NOW)

    def test_09_historical_reader_rejects_invalid_lookahead(self):
        for n in (0,366,True,-1):
            with self.assertRaises(ValueError): make_historical_scope_reader(state_dir=self.d.name,lookahead_days=n)

    def test_10_external_collision_with_existing_booking_is_flagged(self):
        # Uma agenda externa alterada sobre a consulta já marcada localmente.
        from test_google_flow import TZ
        self.events=[{'id':'double-on-existing','status':'confirmed',
            'start':{'dateTime':datetime(2026,10,30,14,tzinfo=TZ).isoformat()},
            'end':{'dateTime':datetime(2026,10,30,15,tzinfo=TZ).isoformat()}}]
        self.api('begin',{'patient':'paciente-ficticio'})
        report=self.api('integrity',{})
        self.assertEqual(report['issues'].get('external_professional_overlap'),1)
        # The operational safety stop is deliberately earlier than the
        # historical click-time check: a corrupt calendar must not even
        # generate another offer.
        with self.assertRaises(LocalIntegrityError):
            self.api('options',{'patient':'paciente-ficticio','time':'10:00'})
        from nexus_adaptacao.operational_safety import OperationalSafety
        self.assertEqual(OperationalSafety(self.db,'test-clinic').status()['state'],'paused')
        a=DurableAgenda.open(self.db,'test-clinic')
        with a.lock:self.assertEqual(a.bookings['reserva'].slot_id,'original')

    def test_11_historical_reader_still_needs_explicit_calendar(self):
        from nexus_engine import ScheduleError
        with self.assertRaises(ValueError): CalendarScope('primary','p','u')


if __name__=='__main__':unittest.main()
