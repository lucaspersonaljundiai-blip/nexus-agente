"""SELF-ACK tests: actual PG adapter via existing simulated SQLite bridge.

No PostgreSQL concurrency/ACL/authentication or analytical-consumption proof.
"""
from dataclasses import replace
import sqlite3
import unittest

from analyst import test_terminal_result as terminal_tests
from link.ledger_pg import PgLedger
from link.terminal_result import acknowledge_terminal, read_terminal_receipt


class AckBridge(terminal_tests.Bridge):
    def execute(self, sql, params):
        result = super().execute(sql, params)
        if 'UPDATE link_event_receipts SET consumed_by' in sql:
            self.terminal = True  # reuse bridge's unknown-commit injection
            if self.owner.fail == 'ack_write': raise RuntimeError('SECRET-ACK')
        return result


class ConsumptionTests(unittest.TestCase):
    def setUp(self):
        terminal_tests.TerminalResultTests.setUp(self)
        with sqlite3.connect(self.path) as db:
            db.execute('ALTER TABLE link_event_receipts ADD COLUMN consumed_by TEXT')
        self.ledger = PgLedger(lambda: AckBridge(self))
        self.run_task()
        self.reference = read_terminal_receipt(self.ledger,event_id='done',
            task_id=self.task.task_id,attempt=1,verified_agent_id=self.profile.agent_id,
            authorized_task_ids=self.scope,enabled=True)
    handler = terminal_tests.TerminalResultTests.handler
    run_task = terminal_tests.TerminalResultTests.run_task
    def ack(self, **changes):
        args = dict(receipt=self.reference,verified_agent_id=self.profile.agent_id,
                    authorized_task_ids=self.scope,enabled=True)
        args.update(changes)
        return acknowledge_terminal(self.ledger, **args)
    def consumed(self):
        with sqlite3.connect(self.path) as db:
            return db.execute("SELECT consumed_by FROM link_event_receipts WHERE event_id='done'").fetchone()[0]
    def test_read_is_not_ack_and_explicit_ack_reopens_idempotently(self):
        self.assertIsNone(self.consumed())
        first = self.ack(); self.assertTrue(first.acknowledged)
        self.assertEqual(first.status,'acknowledged')
        self.ledger = PgLedger(lambda: AckBridge(self))
        replay = self.ack(); self.assertTrue(replay.acknowledged)
        self.assertEqual(replay.status,'duplicate'); self.assertEqual(self.calls,1)
    def test_wrong_digest_execution_identity_and_scope_do_not_ack(self):
        for changes in ({'receipt':replace(self.reference,digest='0'*64)},
                        {'receipt':replace(self.reference,attempt=2)},
                        {'verified_agent_id':'another-consumer'},
                        {'authorized_task_ids':frozenset()}):
            with self.subTest(changes=changes):
                out=self.ack(**changes)
                self.assertFalse(out.acknowledged); self.assertTrue(out.reconciliation_required)
                self.assertIsNone(self.consumed())
    def test_existing_different_consumer_never_overwritten(self):
        with sqlite3.connect(self.path) as db:
            db.execute("UPDATE link_event_receipts SET consumed_by='another-consumer' WHERE event_id='done'")
        self.assertTrue(self.ack().reconciliation_required)
        self.assertEqual(self.consumed(),'another-consumer')
    def test_ack_write_rollback_and_unknown_commit_are_distinct_from_known_ack(self):
        self.fail='ack_write'
        out=self.ack(); self.assertFalse(out.acknowledged); self.assertIsNone(self.consumed())
        self.assertNotIn('SECRET',repr(out)); self.assertFalse(out.retry_allowed)
        self.fail=None; self.unknown=True
        uncertain=self.ack(); self.assertFalse(uncertain.acknowledged)
        self.assertTrue(uncertain.reconciliation_required)
        self.assertEqual(self.consumed(),self.profile.agent_id)
        self.assertEqual(self.ack().status,'duplicate'); self.assertEqual(self.calls,1)
    def test_missing_ack_column_fails_closed_without_affecting_result(self):
        with sqlite3.connect(self.path) as db:
            db.execute('ALTER TABLE link_event_receipts DROP COLUMN consumed_by')
        out=self.ack(); self.assertTrue(out.reconciliation_required)
        with self.ledger.transaction() as tx:
            self.assertIsNotNone(tx.terminal_receipt('done'))
    def test_default_off_touches_no_dependency(self):
        out=acknowledge_terminal(None,receipt=None,verified_agent_id=None,authorized_task_ids=None)
        self.assertEqual(out.status,'disabled'); self.assertFalse(out.acknowledged)


if __name__ == '__main__': unittest.main()
