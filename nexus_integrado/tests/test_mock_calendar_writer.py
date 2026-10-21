"""Offline-only provider adapter CAS, idempotency, durable simulation."""
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from nexus_adaptacao.mock_calendar_writer import (
    SQLiteMockCalendar,CalendarWriteConflict,CalendarWriteRejected)

S=datetime(2026,10,25,12,tzinfo=timezone.utc)
E=S+timedelta(hours=1)

class MockWritesTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)/'mock.sqlite'
        self.p=SQLiteMockCalendar(self.path)
        self.base=dict(calendar_id='test-calendar',event_id='evt1',professional_id='p1',
                       unit_id='u1',start=S,end=E,idempotency_key='request1',expected_revision=0)
    def create(self,**changes):
        return self.p.change(operation='create',**(self.base|changes))
    def test_01_write_and_version(self):
        r=self.create();self.assertEqual((r.revision,r.event_version),(1,1))
        self.assertFalse(r.google_written)
        self.assertEqual(len(self.p.events('test-calendar')),1)
    def test_02_identical_retry_returns_same_receipt(self):
        self.assertEqual(self.create(),self.create())
        self.assertEqual(self.p.revision('test-calendar'),1)
    def test_03_retry_survives_restart(self):
        self.create();self.p=SQLiteMockCalendar(self.path)
        self.assertEqual(self.create().revision,1)
    def test_04_changed_payload_same_key_fails(self):
        self.create()
        with self.assertRaises(CalendarWriteRejected): self.create(end=E+timedelta(minutes=1))
    def test_05_stale_revision_refused(self):
        self.create()
        with self.assertRaises(CalendarWriteConflict):self.create(event_id='evt2',idempotency_key='request2')
    def test_06_same_time_professional_refused(self):
        self.create()
        with self.assertRaises(CalendarWriteConflict):self.create(event_id='evt2',idempotency_key='request2',expected_revision=1)
    def test_07_different_time_accepted(self):
        self.create()
        r=self.create(event_id='evt2',idempotency_key='request2',expected_revision=1,
                      start=E,end=E+timedelta(hours=1))
        self.assertEqual(r.revision,2)
    def test_08_different_calendar_same_professional_overlap_fails(self):
        self.create()
        with self.assertRaises(CalendarWriteConflict): self.create(calendar_id='other-test',event_id='x',idempotency_key='x')
    def test_09_other_professional_other_calendar_accepted(self):
        self.create()
        self.assertEqual(self.create(calendar_id='other-test',event_id='x',
                         idempotency_key='x',professional_id='p2').revision,1)
    def test_10_move_event_with_cas(self):
        self.create()
        r=self.p.change(operation='move',**(self.base|dict(
            idempotency_key='move1',expected_revision=1,expected_event_version=1,
            start=E,end=E+timedelta(hours=1))))
        self.assertEqual((r.revision,r.event_version),(2,2))
    def test_11_moved_event_stale_event_version_fails(self):
        self.test_10_move_event_with_cas()
        with self.assertRaises(CalendarWriteConflict):self.p.change(operation='move',**(self.base|dict(
            idempotency_key='move2',expected_revision=2,expected_event_version=1,
            start=E+timedelta(hours=1),end=E+timedelta(hours=2))))
    def test_12_cancel_is_version_protected(self):
        self.create()
        r=self.p.change(operation='cancel',**(self.base|dict(idempotency_key='cancel',
                               expected_revision=1,expected_event_version=1)))
        self.assertEqual(r.event_version,2)
        self.assertEqual(self.p.events('test-calendar'),())
    def test_13_cancel_retry(self):
        self.create()
        args=self.base|dict(idempotency_key='cancel',expected_revision=1,expected_event_version=1)
        self.assertEqual(self.p.change(operation='cancel',**args), self.p.change(operation='cancel',**args))
    def test_14_cancel_stale_event_version_rejected(self):
        self.create()
        with self.assertRaises(CalendarWriteConflict):self.p.change(operation='cancel',**(self.base|dict(
            idempotency_key='cancel',expected_revision=1,expected_event_version=99)))
    def test_15_before_commit_crash_rolls_back_everything(self):
        with self.assertRaises(OSError):self.create(fail_before_commit=True)
        self.assertEqual(self.p.events('test-calendar'),())
        self.assertEqual(self.p.revision('test-calendar'),0)
        self.assertEqual(self.create().revision,1)
    def test_16_parallel_race_single_winner(self):
        def one(i):
            try:self.create(event_id=f'event{i}',idempotency_key=f'idem{i}');return 'success'
            except CalendarWriteConflict:return 'conflict'
        with ThreadPoolExecutor(max_workers=12) as pool:res=list(pool.map(one,range(12)))
        self.assertEqual(res.count('success'),1)
        self.assertEqual(len(self.p.events('test-calendar')),1)
    def test_17_invalid_clock_rejected(self):
        with self.assertRaises(ValueError):self.create(start=S.replace(tzinfo=None))
    def test_18_invalid_interval(self):
        with self.assertRaises(CalendarWriteRejected):self.create(end=S)
    def test_19_invalid_idempotency(self):
        with self.assertRaises(CalendarWriteRejected):self.create(idempotency_key='')
    def test_20_invalid_revision(self):
        with self.assertRaises(CalendarWriteRejected):self.create(expected_revision=-1)
    def test_21_double_cancel_refused_new_key(self):
        self.test_12_cancel_is_version_protected()
        with self.assertRaises(CalendarWriteConflict):self.p.change(operation='cancel',**(self.base|dict(
            idempotency_key='cancel-new',expected_revision=2,expected_event_version=2)))
    def test_22_event_id_reuse_after_cancellation_fails(self):
        self.test_12_cancel_is_version_protected()
        with self.assertRaises(CalendarWriteConflict):self.create(expected_revision=2,idempotency_key='other')
    def test_23_bad_operation(self):
        with self.assertRaises(CalendarWriteRejected):self.p.change(operation='delete',**self.base)
    def test_24_nonmatching_event_version_on_create(self):
        with self.assertRaises(CalendarWriteRejected):self.create(expected_event_version=1)
    def test_25_wrong_event_identity_on_move_refused(self):
        self.create()
        with self.assertRaises(CalendarWriteConflict):self.p.change(operation='move',**(self.base|dict(
            professional_id='p2',idempotency_key='different',expected_revision=1,expected_event_version=1)))

if __name__=='__main__':unittest.main()
