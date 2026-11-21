"""Failure-injection tests for the isolated development runner's cleanup."""
from pathlib import Path
import subprocess
import tempfile
import unittest

from scripts.v8_native_pg_local_gate import cleanup_cluster


class LocalGateCleanupTests(unittest.TestCase):
    def test_start_ack_timeout_still_stops_postmaster_that_started(self):
        with tempfile.TemporaryDirectory() as folder:
            data = Path(folder)
            (data / "postmaster.pid").write_text("synthetic-pid\n")
            calls = []
            def run(command, label, **kwargs):
                calls.append(label)
                return subprocess.CompletedProcess(command, 0 if label == "stop" else 3)
            result = cleanup_cluster(Path("/synthetic/postgres/bin"), data, run, started=False)
            self.assertEqual(calls, ["stop", "status"])
            self.assertTrue(result["local_server_stopped"])
            self.assertEqual(result["cleanup_status"], "VERIFIED_NOT_RUNNING")

    def test_stop_and_status_timeouts_are_reported_without_masking_gate_result(self):
        with tempfile.TemporaryDirectory() as folder:
            calls = []
            def run(command, label, **kwargs):
                calls.append(label)
                raise subprocess.TimeoutExpired(command, 30)
            result = cleanup_cluster(Path("/synthetic/postgres/bin"), Path(folder), run, started=True)
            self.assertEqual(calls, ["stop", "status"])
            self.assertFalse(result["local_server_stopped"])
            self.assertEqual(result["cleanup_status"], "UNCONFIRMED")
            self.assertEqual([x["step"] for x in result["cleanup_errors"]], ["stop", "status"])


if __name__ == "__main__":
    unittest.main()
