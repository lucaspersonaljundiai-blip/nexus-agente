import json
import tempfile
import unittest
from pathlib import Path
from datetime import datetime, timedelta, timezone
from scripts.run_v6_private_executor import evaluate, main
from scripts.finite_test_admission_policy import Admission


class V6ExecutorTests(unittest.TestCase):
    def setUp(self):
        self.run = "nia-pilot-20261115-v6"
        now = datetime(2026, 11, 15, 20, tzinfo=timezone.utc)
        self.snapshot = dict(
            run_id=self.run, now=now.isoformat(),
            opens_at=(now-timedelta(minutes=1)).isoformat(),
            closes_at=(now+timedelta(minutes=9)).isoformat(),
            authority_until=(now+timedelta(minutes=12)).isoformat(),
            fence_state="READY", relay_enabled=True, active_leases=0,
            unresolved_operations=0, prior_run_same_binding_active=False,
            unique_run_id=True, isolated_calendar_binding=True)

    def test_clean_preflight_only(self):
        self.assertEqual(evaluate(self.snapshot, self.run), Admission.ALLOW)

    def test_reject_v5_identifier(self):
        with self.assertRaises(ValueError):
            evaluate(self.snapshot, "nia-pilot-20261115-v5")

    def test_unknown_operation_holds(self):
        self.snapshot["unresolved_operations"] = None
        self.assertEqual(evaluate(self.snapshot, self.run), Admission.RECOVERY_REQUIRED)

    def test_prior_run_holds(self):
        self.snapshot["prior_run_same_binding_active"] = True
        self.assertEqual(evaluate(self.snapshot, self.run), Admission.RECOVERY_REQUIRED)

    def test_expired_denied(self):
        self.snapshot["now"] = self.snapshot["closes_at"]
        self.assertEqual(evaluate(self.snapshot, self.run), Admission.DENY)

    def test_invalid_snapshot_fails_closed(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/"snapshot.json"
            path.write_text(json.dumps({"run_id": self.run}))
            self.assertEqual(main(["--run-id", self.run, "--snapshot", str(path)]), 2)


if __name__ == "__main__":
    unittest.main()
