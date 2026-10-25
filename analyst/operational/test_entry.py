"""Focused durable-entry checks, reusing PR131 CLI setup."""
import sqlite3
import unittest
from unittest.mock import patch

from analyst.operational import runtime
from analyst.operational.storage import Store, initialize
from analyst.operational import test_runtime as existing_tests
from link.worker_contract import ContractError
from skynet.operational_worker import ANALYST, WORKER


class EntryTests(unittest.TestCase):
    setUp = existing_tests.RuntimeTests.setUp
    cli = existing_tests.RuntimeTests.cli

    def test_pending_survives_exit_first_consume_return_and_replay(self):
        self.assertEqual(self.cli('init')[0], 0)
        code, queued = self.cli('enqueue', '--command', str(self.command_file))
        self.assertEqual((code, queued['status']), (0, 'pending'))
        self.assertEqual(self.cli('status', '--message-id', 'request-1')[1]['status'], 'pending')
        with sqlite3.connect(self.db) as db:
            self.assertEqual(db.execute('SELECT state FROM link_tasks').fetchone()[0], 'pending')
            self.assertEqual(db.execute('SELECT count(*) FROM link_event_receipts').fetchone()[0], 0)
        code, first = self.cli('consume', '--message-id', 'request-1')
        self.assertEqual((code, first['status'], first['analyst_ack']), (0, 'completed', True))
        code, replay = self.cli('consume', '--message-id', 'request-1')
        self.assertEqual(code, 0)
        self.assertEqual(first['result'], replay['result'])
        returned = runtime.read_return(Store(self.db), 'request-1', verified_recipient_id=ANALYST)
        self.assertEqual(returned['result'], first['result'])
        self.assertFalse(returned['self_ack'])
        with sqlite3.connect(self.db) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM link_event_receipts').fetchone()[0], 2)

    def test_conflict_and_host_authority_denied_before_consumption(self):
        initialize(self.db)
        store = Store(self.db)
        runtime.enqueue(store, self.body)
        self.assertEqual(runtime.enqueue(store, self.body)['status'], 'pending')
        with self.assertRaisesRegex(ContractError, '^command_id_conflict$'):
            runtime.enqueue(store, self.body | {'correlation_id': 'other'})
        with self.assertRaisesRegex(ContractError, '^consumer_identity_denied$'):
            runtime.consume(store, 'request-1', verified_executor_id=ANALYST)
        with self.assertRaisesRegex(ContractError, '^return_recipient_denied$'):
            runtime.read_return(store, 'request-1', verified_recipient_id=WORKER)
        with sqlite3.connect(self.db) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM link_event_receipts').fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT state FROM link_tasks').fetchone()[0], 'pending')

    def test_claimed_and_running_expired_remain_uncertain_without_reinvocation(self):
        for stage, expected in [('apply_event', 'claimed'), ('apply_terminal', 'running')]:
            with self.subTest(stage=stage):
                path = self.db.with_name(stage + '.sqlite')
                initialize(path)
                store = Store(path)
                runtime.enqueue(store, self.body)
                with patch.object(runtime, stage, side_effect=ContractError('interruption')):
                    with self.assertRaises(runtime.ReconciliationRequired):
                        runtime.consume(store, 'request-1', verified_executor_id=WORKER)
                if stage == 'apply_terminal':
                    self.assertIsNotNone(store.output)  # worker returned before interruption
                with sqlite3.connect(path) as db:
                    self.assertEqual(db.execute('SELECT state FROM link_tasks').fetchone()[0], expected)
                    db.execute('UPDATE link_tasks SET lease_until=1')
                with patch.object(runtime, 'Child', side_effect=AssertionError('no redispatch')):
                    for _ in range(2):
                        self.assertEqual(runtime.consume(Store(path), 'request-1',
                            verified_executor_id=WORKER)['status'], 'reconciliation_required')
                with sqlite3.connect(path) as db:
                    self.assertEqual(db.execute('SELECT state FROM link_tasks').fetchone()[0], expected)

    def test_expired_pending_is_not_admitted_or_executed(self):
        initialize(self.db)
        store = Store(self.db)
        runtime.enqueue(store, self.body)
        with patch.object(runtime.time, 'time', return_value=self.body['valid_until']):
            with patch.object(runtime, 'Child', side_effect=AssertionError('no worker')):
                self.assertEqual(runtime.consume(store, 'request-1',
                    verified_executor_id=WORKER)['status'], 'pending_expired')
        with sqlite3.connect(self.db) as db:
            self.assertEqual(db.execute('SELECT state FROM link_tasks').fetchone()[0], 'pending')
            self.assertEqual(db.execute('SELECT count(*) FROM link_event_receipts').fetchone()[0], 0)


if __name__ == '__main__':
    unittest.main()
