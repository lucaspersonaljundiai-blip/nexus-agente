"""Tests for explicit, read-only, fail-closed Google mirror reconciliation."""
import tempfile
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

from nexus_adaptacao.durable_agenda import DurableAgenda
from nexus_adaptacao.google_gate import CalendarScope
from nexus_adaptacao.google_readonly import GoogleBusySnapshot, CalendarReadOnlyError
from nexus_adaptacao.reconciliation import VerifiedMirrorLink, reconcile
from nexus_adaptacao.rules import Appointment, Practitioner, ServiceProfile, Slot
from nexus_adaptacao.workflow import ClientPreference, Booking, SimulatedAgenda

NOW = datetime(2026,10,20,15,tzinfo=timezone.utc)
START = NOW + timedelta(days=1)
SC = CalendarScope('nexus-test@example.test','professional','unit')


class ReconciliationTests(unittest.TestCase):
    def setUp(self):
        self.t=tempfile.TemporaryDirectory();self.addCleanup(self.t.cleanup)
        service=ServiceProfile('consult','Medicina',60)
        initial=SimulatedAgenda([service],[Practitioner('professional',frozenset({'Medicina'}))],
            [Slot('s1','consult','professional','unit',START,START+timedelta(hours=1))],
            [ClientPreference('test-only','consult',True)],
            bookings=[Booking('booking','test-only','consult','s1')])
        self.db=Path(self.t.name)/'agenda.sqlite'
        self.agenda=DurableAgenda.create(self.db,'clinic-1',initial)
        self.b=Appointment('google:abc123','redacted','professional','unit',START,START+timedelta(hours=1))
        self.link=VerifiedMirrorLink('booking',SC.calendar_id,self.b.appointment_id)

    def snap(self, *blocks, fetched_at=NOW, end=None, calendar=None):
        return GoogleBusySnapshot(calendar or SC.calendar_id,SC.professional_id,SC.unit_id,
            NOW-timedelta(minutes=1),end or NOW+timedelta(days=3),fetched_at,
            tuple(blocks),'fingerprint')

    def call(self, *blocks, links=None, **kw):
        return reconcile(self.agenda,[SC],[self.snap(*blocks, **kw)],
                         [self.link] if links is None else links,now=NOW)

    def test_01_matching_explicit_link(self):
        r=self.call(self.b)
        self.assertEqual(r.status,'consistent_mirrors')
        self.assertEqual((r.mirrors_validated,r.active_bookings,r.external_blockers),(1,1,1))
        self.assertFalse(r.google_written)

    def test_02_no_link_is_never_inferred_by_time(self):
        r=self.call(self.b,links=[])
        self.assertIn('local_booking_unlinked',r.issues)
        self.assertIn('unlinked_external_professional_overlap',r.issues)
        self.assertEqual(r.mirrors_validated,0)

    def test_03_link_missing_external_event(self):
        self.assertEqual(self.call().issues['linked_external_event_missing_or_moved'],1)

    def test_04_moved_external_blocker_same_id_fails(self):
        moved=replace(self.b,start=START+timedelta(minutes=10))
        self.assertEqual(self.call(moved).issues['linked_event_schedule_changed'],1)

    def test_05_changed_duration_fails(self):
        moved=replace(self.b,end=START+timedelta(minutes=50))
        self.assertIn('linked_event_schedule_changed',self.call(moved).issues)

    def test_06_unlinked_colliding_event_is_flagged_even_with_good_mirror(self):
        other=replace(self.b,appointment_id='google:other')
        r=self.call(self.b,other)
        self.assertEqual(r.mirrors_validated,1)
        self.assertEqual(r.issues['unlinked_external_professional_overlap'],1)

    def test_07_unlinked_nonoverlapping_event_is_safe(self):
        other=replace(self.b,appointment_id='google:other',start=START+timedelta(hours=2),end=START+timedelta(hours=3))
        self.assertEqual(self.call(self.b,other).status,'consistent_mirrors')

    def test_08_wrong_professional_is_not_silently_linked(self):
        link=VerifiedMirrorLink('booking','other.calendar','google:abc123')
        with self.assertRaises(ValueError):self.call(self.b,links=[link])

    def test_09_duplicate_booking_link(self):
        with self.assertRaises(ValueError):self.call(self.b,links=[self.link,self.link])

    def test_10_wrong_calendar_snapshot(self):
        with self.assertRaises(CalendarReadOnlyError):self.call(self.b,calendar='bad')

    def test_11_old_snapshot(self):
        with self.assertRaises(CalendarReadOnlyError):self.call(self.b,fetched_at=NOW-timedelta(minutes=4))

    def test_12_incomplete_window(self):
        with self.assertRaises(CalendarReadOnlyError):self.call(self.b,end=START+timedelta(minutes=30))

    def test_13_invalid_blocker_scope(self):
        bad=replace(self.b,professional_id='somebody-else')
        with self.assertRaises(CalendarReadOnlyError):self.call(bad)

    def test_14_duplicate_blocker_id_fails(self):
        with self.assertRaises(CalendarReadOnlyError):self.call(self.b,self.b)

    def test_15_reopen_db_same_result(self):
        self.agenda=DurableAgenda.open(self.db,'clinic-1')
        self.assertEqual(self.call(self.b).mirrors_validated,1)

    def test_16_wrong_clinic_cannot_use_foreign_booking_link(self):
        initial=SimulatedAgenda([ServiceProfile('consult','Medicina',60)],
            [Practitioner('professional',frozenset({'Medicina'}))],
            [Slot('s1','consult','professional','unit',START,START+timedelta(hours=1))],
            [ClientPreference('test-only','consult',True)])
        second=DurableAgenda.create(self.db,'clinic-2',initial)
        r=reconcile(second,[SC],[self.snap(self.b)],[self.link],now=NOW)
        self.assertEqual(r.issues['link_without_active_booking'],1)

    def test_17_naive_now_rejected(self):
        with self.assertRaises(ValueError):
            reconcile(self.agenda,[SC],[self.snap(self.b)],[self.link],now=NOW.replace(tzinfo=None))

    def test_18_no_scopes_rejected(self):
        with self.assertRaises(ValueError):reconcile(self.agenda,[],[],now=NOW)

    def test_19_bad_link_prefix(self):
        with self.assertRaises(ValueError): VerifiedMirrorLink('booking',SC.calendar_id,'ics:a')

    def test_20_no_patient_identity_in_report(self):
        self.assertNotIn('test-only',str(self.call(self.b)))
        self.assertNotIn("booking_id='booking'",str(self.call(self.b)))

if __name__=='__main__':unittest.main()
