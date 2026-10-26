"""Late retry readback on original PR135; real temporary SQLite, synthetic worker."""
from dataclasses import asdict
from pathlib import Path
from contextlib import closing
import sqlite3
import tempfile
import time
import unittest
from unittest.mock import patch

from analyst.command_contract import AnalystCommand
from analyst.operational import runtime
from analyst.operational.storage import Store, initialize
from link.worker_contract import ContractError
from skynet.operational_worker import ANALYST, WORKER, policy_task


class LateRetryReadback(unittest.TestCase):
    def test_expired_retry_preserves_original_completion(self):
        with tempfile.TemporaryDirectory() as directory:
            db = Path(directory) / "late.sqlite"
            initialize(db)
            now = int(time.time())
            body = asdict(AnalystCommand("late-1", "correlation-late-1", ANALYST,
                WORKER, policy_task("late-1"), now, now + 120))
            original_child = runtime.Child
            worker_starts = []

            def tracked_child(target):
                if target is runtime.worker:
                    worker_starts.append(target)
                return original_child(target)

            def snapshot():
                with closing(sqlite3.connect(db)) as conn, conn:
                    return tuple(conn.execute("SELECT * FROM " + table + " ORDER BY 1").fetchall()
                        for table in ("command_binding", "link_tasks", "link_event_receipts", "external_delivery"))

            with patch.object(runtime, "Child", side_effect=tracked_child):
                first = runtime.submit(Store(db), body)
                self.assertEqual(first["status"], "completed")
                self.assertTrue(first["analyst_ack"])
                self.assertEqual(len(worker_starts), 1)
                before = snapshot()
                for instant in (body["valid_until"], body["valid_until"] + 1):
                    with self.subTest(now=instant), patch.object(runtime.time, "time", return_value=instant):
                        for retry in (body, body | {"correlation_id": "conflicting-late"}):
                            with self.assertRaisesRegex(ContractError, "^command_validity_denied$"):
                                runtime.submit(Store(db), retry)
                        historical = runtime.read_return(Store(db), "late-1",
                            verified_recipient_id=ANALYST)
                        self.assertEqual(historical["status"], "completed")
                        self.assertEqual(historical["result_digest"], first["result_digest"])
                        self.assertEqual(historical["result"], first["result"])
                        self.assertTrue(historical["analyst_ack"])
                        self.assertEqual(runtime.status(Store(db), "late-1"), historical)
                        self.assertEqual(snapshot(), before)
                        self.assertEqual(len(worker_starts), 1)
                self.assertEqual(len(before[0]), 1)
                self.assertEqual(len(before[1]), 1)
                self.assertEqual(len(before[2]), 2)
                self.assertEqual(len(before[3]), 0)


if __name__ == "__main__":
    unittest.main()
