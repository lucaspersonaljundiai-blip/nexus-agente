"""AT066: expiration after admission, before consume; no network or real credentials."""
from contextlib import closing
import sqlite3
import unittest
from unittest.mock import patch
from analyst.operational import test_github_bridge as fixtures
from analyst.operational import github_bridge as bridge, runtime
from analyst.operational.storage import Store
from link.worker_contract import ContractError


class AdmissionExpiryTest(unittest.TestCase):
    def test_expiry_after_enqueue_preserves_pending_without_publication(self):
        fixture = fixtures.GitHubBridgeTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        current = [fixture.command.valid_from]
        original_enqueue = runtime.enqueue

        def enqueue_then_expire(store, body):
            result = original_enqueue(store, body)
            self.assertEqual(result["status"], "pending")
            current[0] = fixture.command.valid_until
            return result

        def snapshot():
            with closing(sqlite3.connect(fixture.path)) as db, db:
                return tuple(db.execute("SELECT * FROM " + table + " ORDER BY 1").fetchall()
                    for table in ("command_binding", "link_tasks", "link_event_receipts", "external_delivery"))

        with patch.object(runtime.time, "time", side_effect=lambda: current[0]), \
             patch.object(runtime, "enqueue", side_effect=enqueue_then_expire) as enqueue, \
             patch.object(runtime, "consume", side_effect=AssertionError("must not consume")) as consume, \
             patch.object(runtime, "worker", side_effect=AssertionError("must not run")) as worker:
            with self.assertRaisesRegex(ContractError, "^command_validity_denied$"):
                fixture.run_bridge(clock=lambda: current[0])
            enqueue.assert_called_once()
            consume.assert_not_called()
            worker.assert_not_called()
            expected = {"status": "pending_expired", "message_id": "signed-1"}
            self.assertEqual(runtime.status(Store(fixture.path), "signed-1"), expected)
            before = snapshot()
            self.assertEqual(tuple(map(len, before)), (1, 1, 0, 1))
            self.assertEqual(before[1][0][4], "pending")
            self.assertEqual(before[0][0][3:], (None, None))
            self.assertEqual(before[3][0][4], "received")
            self.assertIsNone(before[3][0][3])
            self.assertIsNone(before[3][0][5])
            calls_before = list(fixture.http.calls)
            self.assertEqual(bridge.reconcile(Store(fixture.path), fixture.policy,
                fixture.http, "fixture/repository#128:11", enabled=True),
                {"status": "publication_not_attempted"})
            self.assertEqual(fixture.http.calls, calls_before)
            self.assertEqual(snapshot(), before)
            self.assertFalse(any(method == "POST" for method, _ in fixture.http.calls))
            self.assertEqual(len(fixture.http.calls), 1)


if __name__ == "__main__":
    unittest.main()
