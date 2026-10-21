"""Integration-level tests of safe, multi-calendar read-only refresh."""
import tempfile
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

from nexus_adaptacao.durable_agenda import DurableAgenda
from nexus_adaptacao.google_gate import CalendarScope, GoogleReadOnlyGate, make_scheduling_refresh
from nexus_adaptacao.google_readonly import CalendarReadOnlyError, GoogleBusySnapshot
from nexus_adaptacao.rules import Appointment, Practitioner, ServiceProfile, Slot
from nexus_adaptacao.workflow import ClientPreference, SimulatedAgenda

NOW = datetime(2026, 10, 20, 16, tzinfo=timezone.utc)
BASE = NOW + timedelta(days=1)
S1 = CalendarScope('test-a@group.calendar.google.com', 'p1', 'u1')
S2 = CalendarScope('test-b@group.calendar.google.com', 'p2', 'u2')


def fake_snapshot(scope, *, fetched_at=NOW, start=None, end=None, blocks=()):
    return GoogleBusySnapshot(scope.calendar_id, scope.professional_id, scope.unit_id,
                              start or NOW-timedelta(hours=1),
                              end or NOW+timedelta(days=5), fetched_at,
                              tuple(blocks), 'fingerprint-'+scope.professional_id)


def blocker(scope, ident, hour=0):
    return Appointment('google:'+ident, 'fake:'+ident, scope.professional_id,
                       scope.unit_id, BASE+timedelta(hours=hour),
                       BASE+timedelta(hours=hour+1), status='confirmed')


def agenda():
    srv = ServiceProfile('consulta', 'Medicina', 60)
    slots = [Slot('s1','consulta','p1','u1',BASE,BASE+timedelta(hours=1)),
             Slot('s2','consulta','p2','u2',BASE,BASE+timedelta(hours=1))]
    return SimulatedAgenda([srv],[Practitioner('p1',frozenset({'Medicina'})),
                                 Practitioner('p2',frozenset({'Medicina'}))],
                           slots,[ClientPreference('fakepatient','consulta',True,
                                                   waiting_for_new_appointment=True)])


class GoogleGateTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name)/'db.sqlite'
        self.a = DurableAgenda.create(self.path, 'alpha', agenda())
        self.calls = []
        self.data = {S1: fake_snapshot(S1, blocks=[blocker(S1,'b1')]),
                     S2: fake_snapshot(S2, blocks=[blocker(S2,'b2')])}
        self.reader = lambda scope, now: self._read(scope, now)

    def _read(self, scope, now):
        self.calls.append(scope)
        return self.data[scope]

    def gate(self, **params):
        return GoogleReadOnlyGate(self.a,[S1,S2],self.reader,**params)

    def current(self):
        with self.a.lock:
            return dict(self.a.external_blockers)

    def test_01_complete_two_calendar_round_commits(self):
        report = self.gate()(NOW)
        self.assertEqual((report.calendars_checked,report.blockers_loaded,
                          report.future_slots_covered),(2,2,2))
        self.assertEqual(len(self.current()),2)
        self.assertTrue(report.demo_only)
        self.assertEqual(report.calendar_writes,0)

    def test_02_stays_durable_after_restart(self):
        self.gate()(NOW)
        reopened=DurableAgenda.open(self.path,'alpha')
        with reopened.lock:
            self.assertEqual(len(reopened.external_blockers),2)

    def test_03_refresh_removes_only_old_google_blockers(self):
        self.gate()(NOW)
        self.data[S1] = fake_snapshot(S1)
        self.gate()(NOW)
        self.assertEqual(set(self.current()),{'google:b2'})

    def test_04_partial_read_does_not_change_existing_state(self):
        self.gate()(NOW)
        original=self.current()
        self.data[S1] = fake_snapshot(S1)
        self.data[S2] = 'invalid'
        with self.assertRaises(CalendarReadOnlyError): self.gate()(NOW)
        self.assertEqual(self.current(),original)

    def test_05_transport_exception_redacts_secret(self):
        def fail(s,n): raise RuntimeError('SECRET_BEARER_TOKEN')
        with self.assertRaises(CalendarReadOnlyError) as cm:
            GoogleReadOnlyGate(self.a,[S1,S2],fail)(NOW)
        self.assertNotIn('SECRET',str(cm.exception))
        self.assertFalse(self.current())

    def test_06_stale_snapshot_rejected(self):
        self.data[S2] = fake_snapshot(S2,fetched_at=NOW-timedelta(minutes=3))
        with self.assertRaises(CalendarReadOnlyError): self.gate()(NOW)
        self.assertFalse(self.current())

    def test_07_future_snapshot_rejected(self):
        self.data[S2] = fake_snapshot(S2,fetched_at=NOW+timedelta(minutes=2))
        with self.assertRaises(CalendarReadOnlyError): self.gate()(NOW)

    def test_08_uncovered_future_slot_fails_closed(self):
        self.data[S2] = fake_snapshot(S2,end=BASE-timedelta(minutes=1))
        with self.assertRaises(CalendarReadOnlyError): self.gate()(NOW)
        self.assertFalse(self.current())

    def test_09_wrong_calendar_id_fails(self):
        self.data[S2] = replace(fake_snapshot(S2), calendar_id='another')
        with self.assertRaises(CalendarReadOnlyError): self.gate()(NOW)

    def test_10_wrong_professional_fails(self):
        self.data[S1] = replace(fake_snapshot(S1), professional_id='p2')
        with self.assertRaises(CalendarReadOnlyError): self.gate()(NOW)

    def test_11_invalid_blocker_scope_fails(self):
        self.data[S1] = fake_snapshot(S1,blocks=[blocker(S2,'foreign')])
        with self.assertRaises(CalendarReadOnlyError): self.gate()(NOW)

    def test_12_duplicate_id_across_calendars_rejected(self):
        b = blocker(S1,'duplicate')
        self.data[S1] = fake_snapshot(S1,blocks=[b])
        self.data[S2] = fake_snapshot(S2,blocks=[replace(b,professional_id='p2',unit_id='u2')])
        with self.assertRaises(CalendarReadOnlyError): self.gate()(NOW)

    def test_13_missing_calendar_coverage_rejected_before_read(self):
        with self.assertRaises(CalendarReadOnlyError):
            GoogleReadOnlyGate(self.a,[S1],self.reader)(NOW)
        self.assertFalse(self.calls)

    def test_14_duplicate_scope_setup_rejected(self):
        with self.assertRaises(ValueError):
            GoogleReadOnlyGate(self.a,[S1,S1],self.reader)

    def test_15_duplicate_calendar_setup_rejected(self):
        with self.assertRaises(ValueError):
            GoogleReadOnlyGate(self.a,[S1,replace(S2,calendar_id=S1.calendar_id)],self.reader)

    def test_16_preserve_manual_blocker(self):
        manual=Appointment('ics:block','fake:ics','p1','u1',BASE+timedelta(hours=4),
                           BASE+timedelta(hours=5))
        with self.a.lock: self.a.replace_external_blockers([manual],now=NOW)
        self.gate()(NOW)
        self.assertIn('ics:block',self.current())
        self.assertEqual(len(self.current()),3)

    def test_17_local_patient_availability_respects_fetched_blocker(self):
        self.gate()(NOW)
        with self.a.lock:
            ids={s.slot_id for s in self.a.available_for('fakepatient',now=NOW)}
        self.assertEqual(ids,set())
        self.data[S1]=fake_snapshot(S1)
        self.gate()(NOW)
        with self.a.lock:
            self.assertEqual({s.slot_id for s in self.a.available_for('fakepatient',now=NOW)}, {'s1'})

    def test_18_clinics_isolated(self):
        DurableAgenda.create(self.path,'beta',agenda())
        self.gate()(NOW)
        second=DurableAgenda.open(self.path,'beta')
        with second.lock: self.assertFalse(second.external_blockers)

    def test_19_unmapped_new_slot_fails_closed(self):
        with self.a.lock:
            self.a.slots['s3']=Slot('s3','consulta','p1','u2',BASE,BASE+timedelta(hours=1))
        with self.assertRaises(CalendarReadOnlyError):self.gate()(NOW)

    def test_20_naive_now_rejected(self):
        with self.assertRaises(ValueError):self.gate()(datetime(2026,10,20,16))

    def test_21_invalid_max_age_rejected(self):
        with self.assertRaises(ValueError):self.gate(max_age=timedelta(minutes=7))

    def test_22_repeated_identical_sync_is_idempotent_for_occupancy(self):
        self.gate()(NOW); first=self.current()
        self.gate()(NOW)
        self.assertEqual(first,self.current())

    def test_23_manual_blocker_survives_failed_round(self):
        manual=Appointment('ics:keep','fake:ics','p1','u1',BASE+timedelta(hours=4),
                           BASE+timedelta(hours=5))
        with self.a.lock: self.a.replace_external_blockers([manual],now=NOW)
        self.data[S2] = fake_snapshot(S2,end=NOW)
        with self.assertRaises(CalendarReadOnlyError):self.gate()(NOW)
        self.assertEqual(set(self.current()),{'ics:keep'})

    def test_24_small_clock_skew_is_accepted_for_live_http(self):
        self.data[S1]=fake_snapshot(S1,fetched_at=NOW+timedelta(seconds=2))
        self.assertEqual(self.gate()(NOW).calendars_checked,2)

    def test_25_invalid_future_tolerance_rejected(self):
        with self.assertRaises(ValueError):
            GoogleReadOnlyGate(self.a,[S1,S2],self.reader,
                               max_future_skew=timedelta(minutes=2))

    def test_26_scheduling_service_refresh_factory(self):
        refresh=make_scheduling_refresh([S1,S2],self.reader)
        self.assertEqual(refresh(self.a,NOW).blockers_loaded,2)

    def test_27_no_calendar_write_or_messages(self):
        self.gate()(NOW)
        conn=__import__('sqlite3').connect(self.path)
        try:
            self.assertFalse(conn.execute("SELECT name FROM sqlite_master WHERE name='google_outbound_events'").fetchone())
        finally:conn.close()


if __name__ == '__main__':unittest.main()
