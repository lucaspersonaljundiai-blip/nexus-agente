"""Actual PgLedger/PgTransaction through TEST-ONLY SQLite SQL bridge.

Not PostgreSQL syntax/concurrency/ACL proof. No provider or authenticated agent.
"""
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
import sqlite3
import tempfile
import unittest

from analyst.executor import execute_local
from analyst.task_interface import AnalystTask, load_profile
from link.ledger_pg import PgLedger
from link.terminal_result import LocalResult, apply_terminal, read_terminal
from link.worker_contract import ContractError, Lease, WorkerEvent, apply_event


class Bridge:
    def __init__(self, owner):
        self.owner = owner
        self.db = sqlite3.connect(owner.path)
        self.terminal = False
    def __enter__(self): return self
    def __exit__(self, *args): self.db.close()
    @contextmanager
    def transaction(self):
        self.db.execute('BEGIN IMMEDIATE')
        try:
            yield
            self.db.commit()
        except BaseException:
            self.db.rollback()
            raise
        if self.terminal and self.owner.unknown:
            raise RuntimeError('SECRET-COMMIT')
    def execute(self, sql, params):
        terminal_insert = 'INSERT INTO link_event_receipts' in sql and 'terminal_result' in sql
        terminal_update = sql.lstrip().startswith('UPDATE') and params[0] in ('succeeded', 'failed')
        if terminal_update and self.owner.fail == 'before_update': raise RuntimeError('SECRET')
        translated = sql.replace('%s', '?').replace(' FOR UPDATE', '')
        translated = translated.replace('to_timestamp(?)', '?').replace('clock_timestamp()', '1000')
        cursor = self.db.execute(translated, params)
        if terminal_update and self.owner.fail == 'after_update': raise RuntimeError('SECRET')
        if terminal_insert:
            self.terminal = True
            if self.owner.fail == 'after_insert': raise RuntimeError('SECRET')
        class Rows:
            rowcount = cursor.rowcount
            def fetchone(self):
                row = cursor.fetchone()
                if row and 'SELECT task_id,agent_id,attempt,lease_until' in sql:
                    row = (*row[:3], datetime.fromtimestamp(row[3], timezone.utc), *row[4:])
                return row
        return Rows()


class TerminalResultTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.path = str(Path(self.tmp.name) / 'bridge.sqlite')
        self.fail = None; self.unknown = False; self.now = 1000; self.calls = 0
        self.profile = load_profile()
        self.task = AnalystTask('github:fixture/repo:113', 'diagnose_offline', '1.0.0')
        self.lease = Lease(self.task.task_id, self.profile.agent_id, 1, 1100)
        self.scope = frozenset([self.task.task_id])
        with sqlite3.connect(self.path) as db:
            db.executescript('''CREATE TABLE link_tasks(task_id TEXT PRIMARY KEY,
              agent_id TEXT, attempt INTEGER, lease_until INTEGER, state TEXT,
              last_timestamp INTEGER, updated_at INTEGER);
              CREATE TABLE link_event_receipts(event_id TEXT PRIMARY KEY,
              digest TEXT,task_id TEXT,terminal_result TEXT);''')
            db.execute('INSERT INTO link_tasks VALUES(?,?,?,?,?,?,?)',
                (self.task.task_id,self.profile.agent_id,1,1100,'claimed',0,1000))
        self.ledger = PgLedger(lambda: Bridge(self))
    def handler(self, task):
        self.calls += 1
        return LocalResult('completed')
    def run_task(self, **changes):
        args = dict(profile=self.profile,task=self.task,lease=self.lease,
            verified_agent_id=self.profile.agent_id,authorized_task_ids=self.scope,
            ledger=self.ledger,handler=self.handler,clock=lambda:self.now,
            start_event_id='start',terminal_event_id='done',enabled=True,persist_result=True)
        args.update(changes)
        return execute_local(**args)
    def read(self, **changes):
        args = dict(event_id='done',task_id=self.task.task_id,attempt=1,
            verified_agent_id=self.profile.agent_id,authorized_task_ids=self.scope,enabled=True)
        args.update(changes)
        return read_terminal(self.ledger, **args)
    def event(self, status='succeeded'):
        return WorkerEvent(self.task.task_id,self.profile.agent_id,'done',1100,1,1000,status)
    def send(self, result):
        return apply_terminal(self.ledger,self.event(),result,
            verified_agent_id=self.profile.agent_id,authorized_task_ids=self.scope,clock=lambda:1000)
    def test_commit_reopen_read_and_duplicate_bind_result(self):
        out = self.run_task()
        self.assertTrue(out.terminal_recorded); self.assertEqual(out.result,LocalResult('completed'))
        self.ledger = PgLedger(lambda: Bridge(self))
        self.assertEqual(self.read(),out.result)
        self.assertEqual(self.send(LocalResult('completed')),'duplicate')
        with self.assertRaisesRegex(ContractError,'event_id_conflict'):
            self.send(LocalResult('needs_review'))
        self.assertTrue(self.run_task().reconciliation_required); self.assertEqual(self.calls,1)
    def test_used_terminal_id_denies_fresh_task_before_handler(self):
        self.run_task()
        other = replace(self.task, task_id='github:fixture/repo:114')
        lease = replace(self.lease, task_id=other.task_id)
        with sqlite3.connect(self.path) as db:
            db.execute('INSERT INTO link_tasks VALUES(?,?,?,?,?,?,?)',
                (other.task_id,self.profile.agent_id,1,1100,'claimed',0,1000))
        out = self.run_task(task=other,lease=lease,authorized_task_ids=frozenset([other.task_id]),
                            start_event_id='other-start')
        self.assertTrue(out.reconciliation_required); self.assertFalse(out.handler_called)
        self.assertEqual(self.calls,1)
        with self.ledger.transaction() as tx:
            self.assertEqual(tx.lease(other.task_id).status,'claimed')
            self.assertIsNone(tx.receipt('other-start'))
    def test_each_write_failure_rolls_back_terminal_result_and_receipt(self):
        for failure in ('before_update','after_update','after_insert'):
            with self.subTest(failure=failure):
                self.fail = failure
                # Reset test-only fixture, never a production recovery operation.
                with sqlite3.connect(self.path) as db:
                    db.execute('DELETE FROM link_event_receipts')
                    db.execute("UPDATE link_tasks SET state='claimed',last_timestamp=0")
                out = self.run_task()
                self.assertTrue(out.reconciliation_required); self.assertIsNone(out.result)
                self.assertIsNone(self.read()); self.assertNotIn('SECRET',repr(out))
                with self.ledger.transaction() as tx:
                    self.assertEqual(tx.lease(self.task.task_id).status,'running')
                    self.assertIsNone(tx.receipt('done')); self.assertIsNotNone(tx.receipt('start'))
    def test_unknown_commit_recovers_by_read_not_handler_retry(self):
        self.unknown = True
        out = self.run_task()
        self.assertTrue(out.handler_called); self.assertTrue(out.reconciliation_required)
        self.assertFalse(out.terminal_recorded); self.assertIsNone(out.result)
        self.assertEqual(self.read(),LocalResult('completed'))
        self.assertTrue(self.run_task().reconciliation_required); self.assertEqual(self.calls,1)
    def test_arbitrary_output_and_exception_are_never_stored(self):
        out = self.run_task(handler=lambda task: 'SECRET-PAYLOAD')
        self.assertEqual(out.result,LocalResult('invalid_result')); self.assertEqual(out.status,'failed')
        with sqlite3.connect(self.path) as db:
            self.assertNotIn('SECRET',str(db.execute('SELECT * FROM link_event_receipts').fetchall()))
        with self.assertRaisesRegex(ContractError,'invalid_result'):
            LocalResult('SECRET-PAYLOAD')
    def test_read_identity_scope_tamper_and_legacy_fail_closed(self):
        self.run_task()
        for changes in ({'attempt':2},{'verified_agent_id':'other'}, {'authorized_task_ids':frozenset()}):
            with self.subTest(changes=changes), self.assertRaises(ContractError): self.read(**changes)
        with sqlite3.connect(self.path) as db:
            db.execute("UPDATE link_event_receipts SET terminal_result=NULL WHERE event_id='done'")
        with self.assertRaisesRegex(ContractError,'terminal_read_unavailable'): self.read()
        with self.assertRaises(ContractError): self.send(LocalResult('completed'))
    def test_expired_after_handler_no_terminal_result(self):
        def late(task): self.calls+=1; self.now=1100; return LocalResult('completed')
        out = self.run_task(handler=late)
        self.assertTrue(out.reconciliation_required); self.assertIsNone(self.read())
        self.assertIsNone(out.result); self.assertEqual(self.calls,1)
    def test_missing_schema_denies_before_handler_and_v1_still_works(self):
        with sqlite3.connect(self.path) as db:
            db.execute('ALTER TABLE link_event_receipts DROP COLUMN terminal_result')
        self.assertTrue(self.run_task().reconciliation_required); self.assertEqual(self.calls,0)
        out = self.run_task(persist_result=False)
        self.assertTrue(out.terminal_recorded); self.assertIsNone(out.result)
    def test_exception_result_and_read_commit_uncertainty_are_sanitized(self):
        def fail(task): raise RuntimeError('SECRET-HANDLER')
        out = self.run_task(handler=fail)
        self.assertEqual(out.result,LocalResult('handler_failed'))
        real = self.ledger
        class UnknownRead:
            @contextmanager
            def transaction(self):
                with real.transaction() as tx: yield tx
                raise RuntimeError('SECRET-READ-COMMIT')
        self.ledger = UnknownRead()
        with self.assertRaisesRegex(ContractError,'^terminal_read_unavailable$') as caught:
            self.read()
        self.assertNotIn('SECRET',str(caught.exception))
    def test_default_read_off_inert(self):
        self.assertIsNone(read_terminal(None,event_id=None,task_id=None,attempt=None,
            verified_agent_id=None,authorized_task_ids=None))


if __name__ == '__main__': unittest.main()
