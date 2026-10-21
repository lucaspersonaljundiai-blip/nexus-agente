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
    def cancel_new(self, **kwargs):
        params=self.base|dict(
            idempotency_key='cancel-new',expected_revision=1,
            expected_event_version=1)
        return self.p.change(operation='cancel',**(params|kwargs))

    def test_26_wrong_cancel_start_cannot_mutate_event(self):
        self.create()
        with self.assertRaises(CalendarWriteConflict):
            self.cancel_new(start=S+timedelta(minutes=5))
        self.assertEqual(self.p.revision('test-calendar'),1)
        self.assertEqual(self.p.event_state('test-calendar','evt1')[-1],1)

    def test_27_wrong_cancel_end_cannot_mutate_event(self):
        self.create()
        with self.assertRaises(CalendarWriteConflict):
            self.cancel_new(end=E+timedelta(minutes=5))
        self.assertEqual(self.p.revision('test-calendar'),1)
        self.assertEqual(len(self.p.events('test-calendar')),1)

    def test_28_wrong_cancel_both_boundaries_cannot_mutate_event(self):
        self.create()
        with self.assertRaises(CalendarWriteConflict):
            self.cancel_new(start=S+timedelta(hours=1),
                            end=E+timedelta(hours=1))
        self.assertEqual(self.p.event_state('test-calendar','evt1')[4:],(1,1))

    def test_29_shifted_timezone_representation_cannot_cancel(self):
        self.create()
        offset=timezone(timedelta(hours=-3))
        with self.assertRaises(CalendarWriteConflict):
            self.cancel_new(start=S.astimezone(offset),end=E.astimezone(offset))
        self.assertEqual(self.p.revision('test-calendar'),1)

    def test_30_rejected_cancel_key_can_be_retried_with_original_window(self):
        self.create()
        with self.assertRaises(CalendarWriteConflict):
            self.cancel_new(start=S+timedelta(minutes=5))
        result=self.cancel_new()
        self.assertEqual(result.revision,2)
        self.assertEqual(self.p.events('test-calendar'),())
        self.assertEqual(self.cancel_new(),result)

    def test_31_after_move_old_cancel_interval_is_rejected(self):
        self.create()
        updated_start=E
        updated_end=E+timedelta(hours=1)
        self.p.change(operation='move',**(self.base|dict(
            idempotency_key='move-event',expected_revision=1,
            expected_event_version=1,start=updated_start,end=updated_end)))
        with self.assertRaises(CalendarWriteConflict):
            self.cancel_new(idempotency_key='cancel-stale',
                            expected_revision=2,expected_event_version=2)
        self.assertEqual(self.p.revision('test-calendar'),2)
        self.assertEqual(self.p.event_state('test-calendar','evt1')[-1],1)
        applied=self.cancel_new(idempotency_key='cancel-fresh',
                                expected_revision=2,expected_event_version=2,
                                start=updated_start,end=updated_end)
        self.assertEqual(applied.revision,3)

    def test_32_parallel_cancel_and_move_same_revision_one_winner(self):
        self.create()
        def run(op):
            params=self.base|dict(
                idempotency_key=f'intent-{op}',expected_revision=1,
                expected_event_version=1)
            if op=='move':
                params.update(start=E,end=E+timedelta(hours=1))
            try:
                self.p.change(operation=op,**params)
                return 'success'
            except CalendarWriteConflict:
                return 'conflict'
        with ThreadPoolExecutor(max_workers=2) as pool:
            results=list(pool.map(run,('cancel','move')))
        self.assertEqual(results.count('success'),1)
        self.assertEqual(results.count('conflict'),1)
        self.assertEqual(self.p.revision('test-calendar'),2)

    def test_33_parallel_double_cancel_single_winner(self):
        self.create()
        def run(n):
            try:
                self.cancel_new(idempotency_key=f'cancel-{n}')
                return 'ok'
            except CalendarWriteConflict:
                return 'conflict'
        with ThreadPoolExecutor(max_workers=8) as pool:
            result=list(pool.map(run,range(8)))
        self.assertEqual(result.count('ok'),1)
        self.assertEqual(result.count('conflict'),7)
        self.assertEqual(self.p.revision('test-calendar'),2)
        self.assertEqual(self.p.events('test-calendar'),())

    def test_34_double_cancel_same_idempotent_key_reuses_receipt(self):
        self.create()
        with ThreadPoolExecutor(max_workers=8) as pool:
            result=list(pool.map(lambda _:self.cancel_new(),range(8)))
        self.assertEqual(len({x.revision for x in result}),1)
        self.assertEqual(self.p.revision('test-calendar'),2)
        self.assertEqual(self.p.events('test-calendar'),())

    def test_25_wrong_event_identity_on_move_refused(self):
        self.create()
        with self.assertRaises(CalendarWriteConflict):self.p.change(operation='move',**(self.base|dict(
            professional_id='p2',idempotency_key='different',expected_revision=1,expected_event_version=1)))

if __name__=='__main__':unittest.main()
