"""Offline failure-injection suite: no Google, network, messages or real patients."""
import json
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from nexus_adaptacao.calendar_saga import (
    CalendarSaga, SagaCommand, SagaRejected, SimulatedInterruption)
from nexus_adaptacao.mock_calendar_writer import SQLiteMockCalendar

START=datetime(2026,11,3,10,0,tzinfo=timezone.utc)
END=START+timedelta(hours=1)


class CalendarSagaTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.local=Path(self.tmp.name)/'local.sqlite'
        self.external=Path(self.tmp.name)/'external.sqlite'
        self.provider=SQLiteMockCalendar(self.external)
        self.saga=CalendarSaga(self.local,self.provider)
        self.c=SagaCommand(clinic_id='fictional-clinic-A',request_id='rq1',
            operation='create',calendar_id='cal-A',event_id='ev-A',
            professional_id='physician-A',unit_id='unit-A',
            start=START,end=END,expected_revision=0)

    def reboot(self):
        self.provider=SQLiteMockCalendar(self.external)
        self.saga=CalendarSaga(self.local,self.provider)

    def created(self):
        state=self.saga.submit(self.c)
        self.assertEqual(state.status,'committed')
        return state

    def test_01_register_before_external_no_event(self):
        p=self.saga.prepare(self.c)
        self.assertEqual(p.status,'pending')
        self.assertEqual(self.provider.events('cal-A'),())
        self.assertIsNone(self.saga.mirror('fictional-clinic-A','cal-A','ev-A'))
    def test_02_commit_both_stores(self):
        s=self.created()
        self.assertTrue(s.local_mirror_updated)
        self.assertTrue(s.external_receipt_recorded)
        self.assertFalse(s.google_written)
        self.assertEqual(len(self.provider.events('cal-A')),1)
        self.assertEqual(self.saga.mirror(self.c.clinic_id,'cal-A','ev-A')[4:6],(1,1))
    def test_03_rerun_idempotent(self):
        self.assertEqual(self.saga.submit(self.c),self.saga.submit(self.c))
        self.assertEqual(self.provider.revision('cal-A'),1)
    def test_04_replay_after_reboot(self):
        self.created();self.reboot()
        self.assertEqual(self.saga.submit(self.c).status,'committed')
        self.assertEqual(self.provider.revision('cal-A'),1)
    def test_05_reused_request_different_event_rejected(self):
        self.created()
        with self.assertRaises(SagaRejected):
            self.saga.prepare(replace(self.c,event_id='different'))
    def test_06_reused_request_different_time_rejected(self):
        self.saga.prepare(self.c)
        with self.assertRaises(SagaRejected):
            self.saga.prepare(replace(self.c,end=END+timedelta(minutes=5)))
    def test_07_same_event_locked_until_terminal(self):
        self.saga.prepare(self.c)
        with self.assertRaises(SagaRejected):
            self.saga.prepare(replace(self.c,request_id='rq2'))
    def test_08_lock_released_on_success(self):
        self.created()
        move=replace(self.c,request_id='mv1',operation='move',
            expected_revision=1,expected_event_version=1,
            start=END,end=END+timedelta(hours=1))
        self.assertEqual(self.saga.submit(move).status,'committed')
        self.assertEqual(self.provider.revision('cal-A'),2)
    def test_09_cancel_after_create_and_move(self):
        self.test_08_lock_released_on_success()
        cancel=replace(self.c,request_id='cancel',operation='cancel',
            expected_revision=2,expected_event_version=2,
            start=END,end=END+timedelta(hours=1))
        self.assertEqual(self.saga.submit(cancel).status,'committed')
        self.assertFalse(self.saga.mirror(self.c.clinic_id,'cal-A','ev-A')[-1])
        self.assertEqual(self.provider.events('cal-A'),())
    def test_10_cannot_move_without_local_mirror(self):
        with self.assertRaises(SagaRejected):
            self.saga.submit(replace(self.c,operation='move',expected_event_version=1))
    def test_11_cannot_cancel_without_local_mirror(self):
        with self.assertRaises(SagaRejected):
            self.saga.submit(replace(self.c,operation='cancel',expected_event_version=1))
    def test_12_cannot_change_wrong_local_version(self):
        self.created()
        with self.assertRaises(SagaRejected):
            self.saga.prepare(replace(self.c,request_id='mv2',operation='move',
                          expected_revision=1,expected_event_version=99))
    def test_13_cannot_create_reused_event_id(self):
        self.created()
        with self.assertRaises(SagaRejected):
            self.saga.prepare(replace(self.c,request_id='newid',expected_revision=1))
    def test_14_recover_crash_before_external(self):
        with self.assertRaises(SimulatedInterruption):
            self.saga.submit(self.c,interrupt_at='before_external')
        self.assertEqual(self.provider.events('cal-A'),())
        self.reboot()
        self.assertEqual(self.saga.recover(self.c.clinic_id)[0].status,'committed')
    def test_15_recover_crash_after_external(self):
        with self.assertRaises(SimulatedInterruption):
            self.saga.submit(self.c,interrupt_at='after_external')
        self.assertEqual(self.provider.revision('cal-A'),1)
        self.assertEqual(self.saga.status(self.c.clinic_id,self.c.request_id).status,'pending')
        self.reboot()
        self.assertEqual(self.saga.recover(self.c.clinic_id)[0].status,'committed')
        self.assertEqual(self.provider.revision('cal-A'),1)
    def test_16_recover_crash_after_receipt(self):
        with self.assertRaises(SimulatedInterruption):
            self.saga.submit(self.c,interrupt_at='after_receipt')
        p=self.saga.status(self.c.clinic_id,self.c.request_id)
        self.assertEqual(p.status,'external_applied')
        self.assertTrue(p.external_receipt_recorded)
        self.reboot()
        self.assertEqual(self.saga.recover(self.c.clinic_id)[0].status,'committed')
    def test_17_recover_rollback_mirror_when_crash_mid_local_tx(self):
        with self.assertRaises(SimulatedInterruption):
            self.saga.submit(self.c,interrupt_at='before_local_commit')
        self.assertIsNone(self.saga.mirror(self.c.clinic_id,'cal-A','ev-A'))
        self.assertEqual(self.saga.status(self.c.clinic_id,'rq1').status,'external_applied')
        self.reboot()
        self.assertEqual(self.saga.recover(self.c.clinic_id)[0].status,'committed')
        self.assertEqual(self.provider.revision('cal-A'),1)
    def test_18_external_error_requires_manual_review(self):
        # Someone else has taken the slot in the external calendar.
        other=replace(self.c,event_id='other',request_id='external')
        self.provider.change(operation='create', calendar_id='cal-A',event_id='other',
            professional_id=other.professional_id,unit_id=other.unit_id,
            start=START,end=END,idempotency_key='other',expected_revision=0)
        p=self.saga.submit(self.c)
        self.assertEqual(p.status,'review_required')
        self.assertEqual(p.review_reason,'EXTERNAL_REJECTED')
        self.assertIsNone(self.saga.mirror(self.c.clinic_id,'cal-A','ev-A'))
    def test_19_review_retains_lock(self):
        self.test_18_external_error_requires_manual_review()
        with self.assertRaises(SagaRejected):
            self.saga.prepare(replace(self.c,request_id='r2'))
    def test_20_review_never_auto_resubmitted(self):
        self.test_18_external_error_requires_manual_review()
        self.assertEqual(self.saga.recover(self.c.clinic_id),())
        self.assertEqual(self.saga.process(self.c.clinic_id,'rq1').status,'review_required')
    def test_21_unknown_external_timeout_before_call(self):
        with patch.object(self.provider,'change',side_effect=TimeoutError('transport')):
            with self.assertRaises(TimeoutError):self.saga.submit(self.c)
        self.assertEqual(self.saga.status(self.c.clinic_id,'rq1').status,'pending')
        self.assertEqual(self.saga.recover(self.c.clinic_id)[0].status,'committed')
    def test_22_timeout_after_external_commit(self):
        real=self.provider.change
        def accepted_but_timeout(**kwargs):
            real(**kwargs)
            raise TimeoutError('lost response')
        with patch.object(self.provider,'change',side_effect=accepted_but_timeout):
            with self.assertRaises(TimeoutError):self.saga.submit(self.c)
        self.assertEqual(self.provider.revision('cal-A'),1)
        self.reboot()
        self.assertEqual(self.saga.recover(self.c.clinic_id)[0].status,'committed')
        self.assertEqual(self.provider.revision('cal-A'),1)
    def test_23_external_unavailable_keeps_pending_on_recover(self):
        self.saga.prepare(self.c)
        with patch.object(self.provider,'change',side_effect=OSError('unavailable')):
            p=self.saga.recover(self.c.clinic_id)[0]
        self.assertEqual(p.status,'pending')
    def test_24_mirror_tampering_detected_after_external_commit(self):
        with self.assertRaises(SimulatedInterruption):
            self.saga.submit(self.c,interrupt_at='after_receipt')
        # Inject local drift to prove fail closed.
        with sqlite3.connect(self.local) as db:
            db.execute('''INSERT INTO saga_mirrors VALUES (?,?,?,?,?,?,?,?,?,?)''',
              (self.c.clinic_id,'cal-A','ev-A','different','unit-A',START.isoformat(),
               END.isoformat(),9,1,'bad'))
        p=self.saga.process(self.c.clinic_id,'rq1')
        self.assertEqual((p.status,p.review_reason),('review_required','LOCAL_MIRROR_DIVERGED'))
    def test_25_review_after_drift_retains_lock(self):
        self.test_24_mirror_tampering_detected_after_external_commit()
        with self.assertRaises(SagaRejected):
            self.saga.prepare(replace(self.c,request_id='r-new'))
    def test_26_tenant_status_isolation(self):
        self.created()
        with self.assertRaises(LookupError):self.saga.status('other-clinic','rq1')
        self.assertEqual(self.saga.summary('other-clinic'),{})
    def test_27_tenants_same_request_names_do_not_collide(self):
        self.created()
        another=replace(self.c,clinic_id='fictional-B',calendar_id='cal-B',
                        event_id='ev-B',professional_id='p-B',unit_id='unit-B')
        self.assertEqual(self.saga.submit(another).status,'committed')
        self.assertEqual(self.provider.revision('cal-B'),1)
    def test_28_no_shared_db(self):
        with self.assertRaises(SagaRejected):CalendarSaga(self.external,self.provider)
    def test_29_no_other_adapter(self):
        class BadWriter(SQLiteMockCalendar):pass
        with self.assertRaises(SagaRejected):CalendarSaga(self.local,BadWriter(Path(self.tmp.name)/'other.sqlite'))
    def test_30_command_invalid_timezone(self):
        with self.assertRaises(ValueError):self.saga.submit(replace(self.c,start=START.replace(tzinfo=None)))
    def test_31_invalid_revision(self):
        with self.assertRaises(SagaRejected):self.saga.submit(replace(self.c,expected_revision=True))
    def test_32_invalid_kind(self):
        with self.assertRaises(SagaRejected):self.saga.submit(replace(self.c,operation='delete'))
    def test_33_invalid_time(self):
        with self.assertRaises(SagaRejected):self.saga.submit(replace(self.c,end=START))
    def test_34_invalid_event_version_for_create(self):
        with self.assertRaises(SagaRejected):self.saga.submit(replace(self.c,expected_event_version=1))
    def test_35_batch_limit_validation(self):
        with self.assertRaises(ValueError):self.saga.recover(self.c.clinic_id,limit=0)
        with self.assertRaises(ValueError):self.saga.recover(self.c.clinic_id,limit=True)
    def test_36_incoming_request_same_event_concurrent_single_preparation(self):
        commands=[replace(self.c,request_id=f'r{i}') for i in range(12)]
        def reg(cmd):
            try:self.saga.prepare(cmd);return 'ok'
            except SagaRejected:return 'locked'
        with ThreadPoolExecutor(max_workers=12) as exe:
            results=list(exe.map(reg,commands))
        self.assertEqual(results.count('ok'),1)
    def test_37_concurrent_process_same_request_exactly_once(self):
        self.saga.prepare(self.c)
        with ThreadPoolExecutor(max_workers=8) as exe:
            results=list(exe.map(lambda _:self.saga.process(self.c.clinic_id,'rq1'),range(16)))
        self.assertTrue(all(r.status=='committed' for r in results))
        self.assertEqual(self.provider.revision('cal-A'),1)
    def test_38_different_events_same_professional_overlap_review(self):
        a=self.c
        b=replace(a,event_id='ev-B',request_id='rqB')
        self.saga.prepare(a)
        self.saga.prepare(b)
        pa=self.saga.process(a.clinic_id,a.request_id)
        pb=self.saga.process(b.clinic_id,b.request_id)
        self.assertEqual((pa.status,pb.status),('committed','review_required'))
        self.assertEqual(self.provider.revision('cal-A'),1)
    def test_39_parallel_events_nonoverlapping_both_succeed_if_revision_known(self):
        self.created()
        b=replace(self.c,event_id='ev-B',request_id='rq-B',
                  expected_revision=1,start=END,end=END+timedelta(hours=1))
        self.assertEqual(self.saga.submit(b).status,'committed')
        self.assertEqual(self.provider.revision('cal-A'),2)
    def test_40_review_reason_never_contains_external_exception_string(self):
        self.test_18_external_error_requires_manual_review()
        p=self.saga.status(self.c.clinic_id,self.c.request_id)
        self.assertEqual(p.review_reason,'EXTERNAL_REJECTED')
    def test_41_no_sensitive_payload_or_messages_in_progress(self):
        p=self.created()
        self.assertFalse(p.google_written)
        self.assertEqual(p.messages_sent,0)
    def test_42_resume_batched_and_skips_reviews(self):
        a=self.c
        b=replace(a,request_id='b',calendar_id='calendar-B',event_id='ev-B',
                  professional_id='different-P',unit_id='different-U')
        self.saga.prepare(a);self.saga.prepare(b)
        self.assertEqual(len(self.saga.recover(a.clinic_id,limit=1)),1)
        self.assertEqual(len(self.saga.recover(a.clinic_id,limit=1)),1)
        self.assertEqual(self.saga.summary(a.clinic_id),{'committed':2})
    def test_43_cancel_retry_crash_after_external(self):
        self.created()
        x=replace(self.c,request_id='cancel1',operation='cancel',
                  expected_revision=1,expected_event_version=1)
        with self.assertRaises(SimulatedInterruption):
            self.saga.submit(x,interrupt_at='after_external')
        self.reboot()
        self.assertEqual(self.saga.recover(x.clinic_id)[0].status,'committed')
        self.assertEqual(self.provider.revision('cal-A'),2)
        self.assertFalse(self.saga.mirror(x.clinic_id,'cal-A','ev-A')[-1])
    def test_44_move_retry_crash_after_external(self):
        self.created()
        x=replace(self.c,request_id='move1',operation='move',
                  expected_revision=1,expected_event_version=1,
                  start=END,end=END+timedelta(hours=1))
        with self.assertRaises(SimulatedInterruption):
            self.saga.submit(x,interrupt_at='after_external')
        self.reboot()
        self.assertEqual(self.saga.recover(x.clinic_id)[0].status,'committed')
        self.assertEqual(self.provider.revision('cal-A'),2)
    def test_45_racing_request_during_external_applied_is_blocked(self):
        with self.assertRaises(SimulatedInterruption):
            self.saga.submit(self.c,interrupt_at='after_receipt')
        with self.assertRaises(SagaRejected):self.saga.prepare(replace(self.c,request_id='race'))
    def test_46_only_mock_ids_no_patient_payload(self):
        self.saga.prepare(self.c)
        with sqlite3.connect(self.local) as db:
            cmd=db.execute('SELECT command_json FROM saga_intents').fetchone()[0]
        self.assertNotIn('patient',cmd.lower())
    def test_47_receipt_committed_same_transaction(self):
        with self.assertRaises(SimulatedInterruption):
            self.saga.submit(self.c,interrupt_at='before_local_commit')
        with sqlite3.connect(self.local) as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM saga_mirrors').fetchone()[0],0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM saga_locks").fetchone()[0],1)
        self.assertEqual(self.saga.recover(self.c.clinic_id)[0].status,'committed')
        with sqlite3.connect(self.local) as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM saga_mirrors').fetchone()[0],1)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM saga_locks').fetchone()[0],0)

    def external_mutation(self, *, kind='move', end=END):
        # External cancellation must reference the ORIGINAL event interval;
        # only a move supplies its newly desired start/end. Both are valid
        # mutations for testing post-commit divergence against local mirrors.
        original_start = START if kind == 'cancel' else end
        original_end = END if kind == 'cancel' else end+timedelta(hours=1)
        return self.provider.change(operation=kind,calendar_id='cal-A',
            event_id='ev-A',professional_id=self.c.professional_id,
            unit_id=self.c.unit_id,start=original_start,end=original_end,
            idempotency_key=f'outside-{kind}',expected_revision=1,
            expected_event_version=1)

    def test_48_external_moves_event_after_receipt_before_recovery(self):
        with self.assertRaises(SimulatedInterruption):
            self.saga.submit(self.c,interrupt_at='after_receipt')
        self.external_mutation()
        p=self.saga.process(self.c.clinic_id,'rq1')
        self.assertEqual((p.status,p.review_reason),
                         ('review_required','EXTERNAL_DRIFT_AFTER_COMMIT'))
        self.assertIsNone(self.saga.mirror(self.c.clinic_id,'cal-A','ev-A'))

    def test_49_external_cancels_after_commit_before_replay(self):
        with self.assertRaises(SimulatedInterruption):
            self.saga.submit(self.c,interrupt_at='after_external')
        self.external_mutation(kind='cancel')
        self.reboot()
        p=self.saga.recover(self.c.clinic_id)[0]
        self.assertEqual(p.status,'review_required')
        self.assertEqual(p.review_reason,'EXTERNAL_DRIFT_AFTER_COMMIT')
        self.assertIsNone(self.saga.mirror(self.c.clinic_id,'cal-A','ev-A'))

    def test_50_external_new_event_does_not_invalidate_identical_receipt(self):
        with self.assertRaises(SimulatedInterruption):
            self.saga.submit(self.c,interrupt_at='after_receipt')
        self.provider.change(operation='create',calendar_id='cal-A',event_id='ev-C',
            professional_id='other-prof',unit_id='other-unit',
            start=END,end=END+timedelta(hours=1),
            idempotency_key='unrelated',expected_revision=1)
        self.assertEqual(self.saga.recover(self.c.clinic_id)[0].status,'committed')

    def test_51_external_inspection_unavailable_remains_uncommitted(self):
        with self.assertRaises(SimulatedInterruption):
            self.saga.submit(self.c,interrupt_at='after_receipt')
        with patch.object(self.provider,'event_state',side_effect=OSError('no read')):
            with self.assertRaises(OSError):
                self.saga.process(self.c.clinic_id,'rq1')
        self.assertEqual(self.saga.status(self.c.clinic_id,'rq1').status,'external_applied')
        self.assertIsNone(self.saga.mirror(self.c.clinic_id,'cal-A','ev-A'))
        self.assertEqual(self.saga.recover(self.c.clinic_id)[0].status,'committed')

    def test_52_recover_handles_read_unavailable_without_false_success(self):
        with self.assertRaises(SimulatedInterruption):
            self.saga.submit(self.c,interrupt_at='after_receipt')
        with patch.object(self.provider,'event_state',side_effect=OSError('offline')):
            p=self.saga.recover(self.c.clinic_id)[0]
        self.assertEqual(p.status,'external_applied')

    def test_53_external_moved_during_verification_forces_review(self):
        with self.assertRaises(SimulatedInterruption):
            self.saga.submit(self.c,interrupt_at='after_receipt')
        real=self.provider.event_state
        def race(calendar_id,event_id):
            self.external_mutation()
            return real(calendar_id,event_id)
        with patch.object(self.provider,'event_state',side_effect=race):
            p=self.saga.process(self.c.clinic_id,'rq1')
        self.assertEqual(p.status,'review_required')

    def test_54_readonly_external_state_returns_tombstone(self):
        self.created()
        state=self.provider.event_state('cal-A','ev-A')
        self.assertEqual((state[4],state[5]),(1,1))
        self.external_mutation(kind='cancel')
        state=self.provider.event_state('cal-A','ev-A')
        self.assertEqual((state[4],state[5]),(2,0))

    def test_55_explicit_missing_external_event_fails_closed(self):
        with self.assertRaises(SimulatedInterruption):
            self.saga.submit(self.c,interrupt_at='after_receipt')
        with sqlite3.connect(self.external) as db:
            db.execute("DELETE FROM mock_events WHERE calendar_id='cal-A' AND event_id='ev-A'")
        self.assertEqual(self.saga.process(self.c.clinic_id,'rq1').status,
                         'review_required')

    def test_56_sqlite_files_private_on_posix(self):
        import os
        if os.name != 'posix':
            self.skipTest('POSIX permission test')
        self.assertEqual(self.local.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.external.stat().st_mode & 0o777, 0o600)

    def test_57_multiple_reviews_do_not_report_false_commits(self):
        self.provider.change(operation='create',calendar_id='cal-A',
            event_id='occupied',professional_id='physician-A',unit_id='unit-A',
            start=START,end=END,idempotency_key='already-occupied',expected_revision=0)
        self.saga.submit(self.c)
        self.assertEqual(self.saga.summary(self.c.clinic_id),{'review_required':1})
        self.reboot()
        self.assertEqual(self.saga.recover(self.c.clinic_id),())
        self.assertEqual(self.saga.summary(self.c.clinic_id),{'review_required':1})

    def test_58_many_staggered_restarts_never_duplicate_external_changes(self):
        points=['before_external','after_external','after_receipt',
                'before_local_commit',None]
        for i in range(60):
            s=START+timedelta(hours=2*i)
            cmd=replace(self.c,request_id=f'stress-{i}',event_id=f'stress-event-{i}',
                start=s,end=s+timedelta(hours=1),expected_revision=i)
            try:
                self.saga.submit(cmd,interrupt_at=points[i%len(points)])
            except SimulatedInterruption:
                pass
            self.reboot()
            p=self.saga.recover(self.c.clinic_id)
            if p:self.assertEqual(p[0].status,'committed')
        self.assertEqual(self.provider.revision('cal-A'),60)
        self.assertEqual(len(self.provider.events('cal-A')),60)
        self.assertEqual(self.saga.summary(self.c.clinic_id),{'committed':60})

    def cancellation(self, request='safe-cancel', **updates):
        fields=dict(request_id=request,operation='cancel',
                    expected_revision=1,expected_event_version=1)
        return replace(self.c,**(fields|updates))

    def test_60_stale_cancel_start_refused_before_provider_call(self):
        self.created()
        command=self.cancellation(start=START+timedelta(minutes=10))
        with self.assertRaises(SagaRejected):
            self.saga.submit(command)
        self.assertEqual(self.provider.revision('cal-A'),1)
        self.assertTrue(self.provider.event_state('cal-A','ev-A')[-1])
        self.assertEqual(self.saga.summary(self.c.clinic_id),{'committed':1})

    def test_61_stale_cancel_end_refused_before_journal_intent(self):
        self.created()
        command=self.cancellation(end=END+timedelta(minutes=10))
        with self.assertRaises(SagaRejected):
            self.saga.prepare(command)
        self.assertEqual(self.provider.revision('cal-A'),1)
        self.assertEqual(self.saga.summary(self.c.clinic_id),{'committed':1})

    def test_62_cancellation_with_same_instant_other_timezone_is_reissued(self):
        self.created()
        offset=timezone(timedelta(hours=-3))
        command=self.cancellation(start=START.astimezone(offset),
                                  end=END.astimezone(offset))
        with self.assertRaises(SagaRejected):
            self.saga.prepare(command)
        self.assertEqual(self.provider.revision('cal-A'),1)

    def test_63_rejected_cancel_has_no_lock_and_correct_cancel_can_finish(self):
        self.created()
        with self.assertRaises(SagaRejected):
            self.saga.submit(self.cancellation(start=START+timedelta(minutes=1)))
        progress=self.saga.submit(self.cancellation())
        self.assertEqual(progress.status,'committed')
        self.assertEqual(self.provider.revision('cal-A'),2)
        self.assertEqual(self.provider.events('cal-A'),())

    def test_64_old_event_window_after_saga_move_denied(self):
        self.created()
        self.saga.submit(replace(self.c,request_id='mv-race',
                                 operation='move',start=END,
                                 end=END+timedelta(hours=1),
                                 expected_revision=1,expected_event_version=1))
        stale=self.cancellation(request='stale-after-move',
                                expected_revision=2,
                                expected_event_version=2)
        with self.assertRaises(SagaRejected):
            self.saga.submit(stale)
        self.assertTrue(self.provider.event_state('cal-A','ev-A')[-1])
        self.assertEqual(self.provider.revision('cal-A'),2)

    def test_65_external_move_during_cancel_pending_does_not_cancel(self):
        self.created()
        cmd=self.cancellation()
        self.saga.prepare(cmd)
        self.provider.change(operation='move',calendar_id='cal-A',
                             event_id='ev-A',professional_id='physician-A',
                             unit_id='unit-A',start=END,
                             end=END+timedelta(hours=1),
                             idempotency_key='external-move',
                             expected_revision=1,expected_event_version=1)
        result=self.saga.process(cmd.clinic_id,cmd.request_id)
        self.assertEqual(result.status,'review_required')
        self.assertEqual(self.provider.revision('cal-A'),2)
        self.assertEqual(len(self.provider.events('cal-A')),1)

    def test_66_safe_cancel_replay_after_external_commit_only_once(self):
        self.created()
        cmd=self.cancellation()
        with self.assertRaises(SimulatedInterruption):
            self.saga.submit(cmd,interrupt_at='after_external')
        self.reboot()
        self.assertEqual(self.saga.recover(cmd.clinic_id)[0].status,'committed')
        self.assertEqual(self.provider.revision('cal-A'),2)
        self.assertEqual(self.saga.submit(cmd).status,'committed')
        self.assertEqual(self.provider.revision('cal-A'),2)

    def test_59_parallel_cross_clinic_independent_calendars(self):
        commands=[replace(self.c,clinic_id=f'c{i}',request_id='shared-request',
            calendar_id=f'calendar{i}',event_id=f'event{i}',
            professional_id=f'doctor{i}',unit_id=f'unit{i}') for i in range(24)]
        with ThreadPoolExecutor(max_workers=8) as exe:
            result=list(exe.map(self.saga.submit,commands))
        self.assertTrue(all(r.status=='committed' for r in result))
        self.assertEqual(len([self.saga.summary(f'c{i}') for i in range(24)]),24)
        self.assertEqual(self.saga.summary(self.c.clinic_id),{})


    def _corrupt_command(self, raw, *, matching_fingerprint=False):
        import hashlib
        with sqlite3.connect(self.local) as db:
            if matching_fingerprint:
                db.execute('''UPDATE saga_intents
                    SET command_json=?,fingerprint=?
                    WHERE clinic_id=? AND request_id=?''',
                    (raw,hashlib.sha256(raw.encode()).hexdigest(),
                     self.c.clinic_id,self.c.request_id))
            else:
                db.execute('''UPDATE saga_intents SET command_json=?
                    WHERE clinic_id=? AND request_id=?''',
                    (raw,self.c.clinic_id,self.c.request_id))

    def _receipt_pending(self):
        with self.assertRaises(SimulatedInterruption):
            self.saga.submit(self.c,interrupt_at='after_receipt')
        self.assertEqual(self.provider.revision('cal-A'),1)

    def _corrupt_receipt(self, value):
        with sqlite3.connect(self.local) as db:
            db.execute('''UPDATE saga_intents SET receipt_json=?
                WHERE clinic_id=? AND request_id=?''',
                (value,self.c.clinic_id,self.c.request_id))

    def _assert_quarantined(self, code):
        progress=self.saga.process(self.c.clinic_id,self.c.request_id)
        self.assertEqual((progress.status,progress.review_reason),
                         ('review_required',code))
        self.assertIsNone(self.saga.mirror(self.c.clinic_id,'cal-A','ev-A'))
        self.assertEqual(self.saga.recover(self.c.clinic_id),())
        with sqlite3.connect(self.local) as db:
            self.assertEqual(db.execute(
                'SELECT COUNT(*) FROM saga_locks WHERE clinic_id=?',
                (self.c.clinic_id,)).fetchone()[0],1)

    def test_67_invalid_command_json_keeps_lock_and_never_writes(self):
        self.saga.prepare(self.c)
        self._corrupt_command('{invalid')
        self._assert_quarantined('INVALID_SAGA_COMMAND')
        self.assertEqual(self.provider.revision('cal-A'),0)

    def test_68_changed_valid_command_with_stale_fingerprint_is_rejected(self):
        self.saga.prepare(self.c)
        altered=self.saga._serialize(replace(self.c,start=START+timedelta(minutes=15)))
        self._corrupt_command(altered)
        self._assert_quarantined('INVALID_SAGA_COMMAND')
        self.assertEqual(self.provider.revision('cal-A'),0)

    def test_69_wrong_tenant_command_even_with_recomputed_hash_is_rejected(self):
        self.saga.prepare(self.c)
        altered=self.saga._serialize(replace(self.c,clinic_id='foreign-clinic'))
        self._corrupt_command(altered,matching_fingerprint=True)
        self._assert_quarantined('INVALID_SAGA_COMMAND')
        self.assertEqual(self.provider.revision('cal-A'),0)

    def test_70_wrong_request_id_even_with_recomputed_hash_is_rejected(self):
        self.saga.prepare(self.c)
        altered=self.saga._serialize(replace(self.c,request_id='foreign-request'))
        self._corrupt_command(altered,matching_fingerprint=True)
        self._assert_quarantined('INVALID_SAGA_COMMAND')
        self.assertEqual(self.provider.revision('cal-A'),0)

    def test_71_invalid_operation_even_with_recomputed_hash_is_rejected(self):
        self.saga.prepare(self.c)
        altered=self.saga._serialize(replace(self.c,operation='delete'))
        self._corrupt_command(altered,matching_fingerprint=True)
        self._assert_quarantined('INVALID_SAGA_COMMAND')
        self.assertEqual(self.provider.revision('cal-A'),0)

    def test_72_recovery_batch_isolates_corrupt_command(self):
        other=replace(self.c,request_id='second',calendar_id='cal-B',
                      event_id='ev-B',professional_id='doctor-B',unit_id='unit-B')
        self.saga.prepare(self.c)
        self.saga.prepare(other)
        self._corrupt_command('{broken')
        result=self.saga.recover(self.c.clinic_id)
        self.assertEqual([x.status for x in result],['review_required','committed'])
        self.assertEqual(self.provider.revision('cal-A'),0)
        self.assertEqual(self.provider.revision('cal-B'),1)
        self.assertEqual(self.saga.summary(self.c.clinic_id),
                         {'review_required':1,'committed':1})

    def test_73_malformed_receipt_cannot_become_local_confirmation(self):
        self._receipt_pending()
        self._corrupt_receipt('not-json')
        self._assert_quarantined('INVALID_EXTERNAL_RECEIPT')
        self.assertEqual(self.provider.revision('cal-A'),1)

    def test_74_null_receipt_keeps_external_booking_for_review(self):
        self._receipt_pending()
        self._corrupt_receipt(None)
        self._assert_quarantined('INVALID_EXTERNAL_RECEIPT')
        self.assertEqual(self.provider.revision('cal-A'),1)

    def test_75_receipt_duplicate_keys_are_not_interpreted_as_success(self):
        self._receipt_pending()
        self._corrupt_receipt(
            '{"event_id":"ev-A","event_id":"ev-A","revision":1,'
            '"event_version":1,"simulated":true,"google_written":false}')
        self._assert_quarantined('INVALID_EXTERNAL_RECEIPT')
        self.assertEqual(self.provider.revision('cal-A'),1)

    def test_76_receipt_cannot_claim_google_write_or_fake_success(self):
        self._receipt_pending()
        self._corrupt_receipt(json.dumps({
            'event_id':'ev-A','revision':1,'event_version':1,
            'simulated':True,'google_written':True}))
        self._assert_quarantined('INVALID_EXTERNAL_RECEIPT')
        self.assertEqual(self.provider.revision('cal-A'),1)

    def test_77_invalid_receipt_version_cannot_create_local_mirror(self):
        self._receipt_pending()
        self._corrupt_receipt(json.dumps({
            'event_id':'ev-A','revision':1,'event_version':999,
            'simulated':True,'google_written':False}))
        self._assert_quarantined('INVALID_EXTERNAL_RECEIPT')
        self.assertEqual(self.provider.revision('cal-A'),1)

    def test_78_receipt_changed_after_external_check_rolls_back_mirror(self):
        self._receipt_pending()
        original=self.provider.event_state
        def drift_between_checks(calendar,event):
            result=original(calendar,event)
            with sqlite3.connect(self.local) as db:
                db.execute('''UPDATE saga_intents SET receipt_json=?
                    WHERE clinic_id=? AND request_id=?''',
                    (json.dumps({'event_id':'ev-A','revision':2,'event_version':1,
                                 'simulated':True,'google_written':False}),
                     self.c.clinic_id,self.c.request_id))
            return result
        with patch.object(self.provider,'event_state',side_effect=drift_between_checks):
            progress=self.saga.process(self.c.clinic_id,self.c.request_id)
        self.assertEqual((progress.status,progress.review_reason),
                         ('review_required','LOCAL_MIRROR_DIVERGED'))
        self.assertIsNone(self.saga.mirror(self.c.clinic_id,'cal-A','ev-A'))
        self.assertEqual(self.provider.revision('cal-A'),1)
        self.assertEqual(self.saga.recover(self.c.clinic_id),())


    def test_79_saga_command_duplicate_json_field_quarantined(self):
        self.saga.prepare(self.c)
        raw=self.saga._serialize(self.c)
        tampered=raw.replace('"operation":"create"',
                             '"operation":"cancel","operation":"create"')
        self.assertNotEqual(raw,tampered)
        self._corrupt_command(tampered,matching_fingerprint=True)
        self._assert_quarantined('INVALID_SAGA_COMMAND')
        self.assertEqual(self.provider.revision('cal-A'),0)

    def test_80_saga_command_duplicate_identity_quarantined(self):
        self.saga.prepare(self.c)
        raw=self.saga._serialize(self.c)
        tampered=raw.replace('"clinic_id":"fictional-clinic-A"',
                             '"clinic_id":"another","clinic_id":"fictional-clinic-A"')
        self.assertNotEqual(raw,tampered)
        self._corrupt_command(tampered,matching_fingerprint=True)
        self._assert_quarantined('INVALID_SAGA_COMMAND')
        self.assertEqual(self.provider.revision('cal-A'),0)

    def test_81_saga_command_nonfinite_constant_quarantined(self):
        self.saga.prepare(self.c)
        raw=self.saga._serialize(self.c).replace(
            '"expected_revision":0','"expected_revision":NaN')
        self._corrupt_command(raw,matching_fingerprint=True)
        self._assert_quarantined('INVALID_SAGA_COMMAND')
        self.assertEqual(self.provider.revision('cal-A'),0)

    def test_82_saga_command_nonobject_quarantined(self):
        self.saga.prepare(self.c)
        self._corrupt_command('["not","a","command"]',matching_fingerprint=True)
        self._assert_quarantined('INVALID_SAGA_COMMAND')
        self.assertEqual(self.provider.revision('cal-A'),0)

    def test_83_receipt_must_match_expected_calendar_revision(self):
        self._receipt_pending()
        self._corrupt_receipt(json.dumps({
            'event_id':'ev-A','revision':5,'event_version':1,
            'simulated':True,'google_written':False}))
        self._assert_quarantined('INVALID_EXTERNAL_RECEIPT')
        self.assertEqual(self.provider.revision('cal-A'),1)

    def test_84_receipt_zero_revision_is_rejected(self):
        self._receipt_pending()
        self._corrupt_receipt(json.dumps({
            'event_id':'ev-A','revision':0,'event_version':1,
            'simulated':True,'google_written':False}))
        self._assert_quarantined('INVALID_EXTERNAL_RECEIPT')
        self.assertEqual(self.provider.revision('cal-A'),1)

    def test_85_receipt_boolean_revision_is_rejected(self):
        self._receipt_pending()
        self._corrupt_receipt(json.dumps({
            'event_id':'ev-A','revision':True,'event_version':1,
            'simulated':True,'google_written':False}))
        self._assert_quarantined('INVALID_EXTERNAL_RECEIPT')
        self.assertEqual(self.provider.revision('cal-A'),1)

    def test_86_receipt_wrong_event_version_is_rejected(self):
        self._receipt_pending()
        self._corrupt_receipt(json.dumps({
            'event_id':'ev-A','revision':1,'event_version':2,
            'simulated':True,'google_written':False}))
        self._assert_quarantined('INVALID_EXTERNAL_RECEIPT')
        self.assertEqual(self.provider.revision('cal-A'),1)

    def test_87_valid_receipt_after_revision_one_can_still_recover(self):
        unrelated=replace(self.c, request_id='earlier',event_id='ev-earlier',
            professional_id='other-prof',unit_id='other-unit',
            start=START-timedelta(hours=2),end=START-timedelta(hours=1))
        self.assertEqual(self.saga.submit(unrelated).status,'committed')
        latest=replace(self.c,expected_revision=1)
        with self.assertRaises(SimulatedInterruption):
            self.saga.submit(latest,interrupt_at='after_receipt')
        self.assertEqual(self.saga.recover(self.c.clinic_id)[0].status,'committed')
        self.assertEqual(self.provider.revision('cal-A'),2)
        self.assertEqual(len(self.provider.events('cal-A')),2)



if __name__=='__main__':unittest.main()
