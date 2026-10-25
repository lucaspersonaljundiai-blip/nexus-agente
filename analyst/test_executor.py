"""Deterministic local handler + existing TEST-ONLY SQLite; no real agent/auth."""
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
import tempfile
import unittest
from analyst.executor import execute_local
from analyst.task_interface import AnalystTask, load_profile
from analyst.test_task_interface import SQLiteFixture
from link.worker_contract import Lease


class ExecutorTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.path=str(Path(self.tmp.name)/'fixture.sqlite')
        self.db=SQLiteFixture(self.path);self.profile=load_profile()
        self.task=AnalystTask('github:fixture/repo:113','diagnose_offline','1.0.0')
        self.lease=Lease(self.task.task_id,self.profile.agent_id,1,1100)
        self.db.grant(self.lease,1000);self.now=1000;self.calls=[]
    def handler(self,task):
        self.assertEqual(self.db.read(task.task_id).status,'running')
        self.calls.append(task.task_id)
    def run_task(self,**changes):
        args=dict(profile=self.profile,task=self.task,lease=self.lease,
            verified_agent_id=self.profile.agent_id,
            authorized_task_ids=frozenset([self.task.task_id]),ledger=self.db,
            handler=self.handler,clock=lambda:self.now,start_event_id='start-1',
            terminal_event_id='done-1',enabled=True)
        args.update(changes);return execute_local(**args)
    def test_default_off_does_not_touch_dependencies(self):
        result=execute_local(profile=None,task=None,lease=None,verified_agent_id=None,
            authorized_task_ids=None,ledger=None,handler=None,clock=None,
            start_event_id=None,terminal_event_id=None)
        self.assertEqual(result.status,'disabled');self.assertEqual(self.calls,[])
    def test_actual_running_commit_before_handler_and_terminal_then_replay(self):
        first=self.run_task();self.assertEqual(first.status,'succeeded')
        self.assertTrue(first.terminal_recorded);self.assertFalse(first.retry_allowed)
        self.db=SQLiteFixture(self.path)
        replay=self.run_task();self.assertTrue(replay.reconciliation_required)
        self.assertFalse(replay.handler_called);self.assertEqual(len(self.calls),1)
        changed=self.run_task(start_event_id='different-start',terminal_event_id='different-done')
        self.assertTrue(changed.reconciliation_required);self.assertEqual(len(self.calls),1)
    def test_scope_identity_and_stale_lease_deny_without_handler(self):
        for changes in ({'verified_agent_id':'other'}, {'authorized_task_ids':frozenset()},
                        {'lease':replace(self.lease,attempt=2)},
                        {'task':replace(self.task,activity='send_external')}):
            result=self.run_task(**changes)
            self.assertTrue(result.reconciliation_required);self.assertFalse(result.handler_called)
        self.assertEqual(self.calls,[])
    def test_unknown_running_commit_never_calls_handler_or_retries(self):
        real=self.db
        class UnknownCommit:
            @contextmanager
            def transaction(self):
                with real.transaction() as tx:yield tx
                raise RuntimeError('PRIVATE-DB-SENTINEL')
        result=self.run_task(ledger=UnknownCommit())
        self.assertTrue(result.reconciliation_required);self.assertFalse(result.handler_called)
        self.assertNotIn('SENTINEL',repr(result));self.assertEqual(self.calls,[])
        self.assertTrue(self.run_task().reconciliation_required);self.assertEqual(self.calls,[])
    def test_expiry_during_post_claim_read_prevents_handler(self):
        real=self.db;owner=self
        class SlowRead:
            def __init__(self):self.count=0
            @contextmanager
            def transaction(self):
                self.count+=1
                with real.transaction() as tx:yield tx
                if self.count==2:owner.now=1100
        result=self.run_task(ledger=SlowRead())
        self.assertTrue(result.reconciliation_required);self.assertFalse(result.handler_called)
    def test_handler_failure_sanitized_and_no_retry(self):
        def fail(task):self.calls.append(task.task_id);raise RuntimeError('PRIVATE-HANDLER-SENTINEL')
        result=self.run_task(handler=fail)
        self.assertEqual(result.status,'failed');self.assertTrue(result.terminal_recorded)
        self.assertNotIn('SENTINEL',repr(result));self.assertFalse(result.retry_allowed)
        self.assertTrue(self.run_task().reconciliation_required);self.assertEqual(len(self.calls),1)
    def test_expiry_during_handler_discards_terminal_success_requires_reconcile(self):
        def late(task):self.calls.append(task.task_id);self.now=1100
        result=self.run_task(handler=late)
        self.assertTrue(result.handler_called);self.assertTrue(result.reconciliation_required)
        self.assertFalse(result.terminal_recorded);self.assertEqual(self.db.read(self.task.task_id).status,'running')
    def test_terminal_commit_unknown_does_not_reexecute_handler(self):
        real=self.db
        class UnknownTerminal:
            def __init__(self):self.count=0
            @contextmanager
            def transaction(self):
                self.count+=1
                with real.transaction() as tx:yield tx
                if self.count==3:raise RuntimeError('PRIVATE-COMMIT-SENTINEL')
        result=self.run_task(ledger=UnknownTerminal())
        self.assertTrue(result.handler_called);self.assertTrue(result.reconciliation_required)
        self.assertFalse(result.terminal_recorded);self.assertFalse(result.retry_allowed)
        self.assertTrue(self.run_task().reconciliation_required);self.assertEqual(len(self.calls),1)


if __name__=='__main__':unittest.main()
