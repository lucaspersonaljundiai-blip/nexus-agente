"""Regression of optional OFFLINE M0 observed stage count; synthetic input only.

No network, provider, SQL, patient data, START, or claim of M0 approval.
"""
from datetime import datetime, timedelta, timezone
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / "tools" / "trinity_m0_receipt_sanity.py"
spec = importlib.util.spec_from_file_location("trinity_m0_count_check", SCRIPT)
checker = importlib.util.module_from_spec(spec)
spec.loader.exec_module(checker)


def fixture():
    start = datetime(2026, 11, 17, 12, 0, tzinfo=timezone.utc)
    events = []
    for i, stage in enumerate(checker.STAGES):
        event = {
            "stage": stage, "run_id": "synthetic-count-run",
            "source_sha": "a" * 40, "outcome": "observed",
            "occurred_at_utc": (start + timedelta(seconds=i * 15)).isoformat(),
            "receipt_url": "https://example.invalid/sanitized",
        }
        if stage in checker.DECISION_STAGES:
            event.update(offer_ref="opaque-offer", slot_ref="opaque-slot")
        if stage == "offer":
            event.update(
                ttl_seconds=300,
                expires_at_utc=(start + timedelta(seconds=i * 15 + 300)).isoformat(),
            )
        events.append(event)
    return {"run_id": "synthetic-count-run", "source_sha": "a" * 40,
            "environment": "TEST", "events": events}


class ObservedStageCountTest(unittest.TestCase):
    def test_ten_present_and_ten_observed(self):
        result = checker.inspect(fixture())
        self.assertEqual(result["observed_stages"], 10)
        self.assertEqual(result["classification"], "CONSISTENT_FOR_HUMAN_REVIEW")
        self.assertFalse(result["m0_homologated"])

    def test_ten_present_and_nine_observed(self):
        packet = fixture()
        packet["events"][0]["outcome"] = "unobserved"
        result = checker.inspect(packet)
        self.assertEqual(result["observed_stages"], 9)
        self.assertEqual(result["classification"], "INCOMPLETE")
        self.assertIn("unobserved_event_stage", result["issues"])
        self.assertFalse(result["m0_homologated"])

    def test_ten_present_and_zero_observed(self):
        packet = fixture()
        for event in packet["events"]:
            event["outcome"] = "unobserved"
        result = checker.inspect(packet)
        self.assertEqual(result["observed_stages"], 0)
        self.assertEqual(result["classification"], "INCOMPLETE")
        self.assertFalse(result["m0_homologated"])

    def test_five_present_and_five_observed(self):
        packet = fixture()
        packet["events"] = packet["events"][:5]
        result = checker.inspect(packet)
        self.assertEqual(result["observed_stages"], 5)
        self.assertEqual(result["classification"], "INCOMPLETE")
        self.assertEqual(len(result["missing_stages"]), 5)
        self.assertFalse(result["m0_homologated"])

    def test_duplicate_stage_never_inflates_count(self):
        packet = fixture()
        packet["events"].append(dict(packet["events"][0]))
        result = checker.inspect(packet)
        self.assertEqual(result["observed_stages"], 10)
        self.assertEqual(result["classification"], "INCONSISTENT")
        self.assertIn("duplicate_stage_record", result["issues"])
        self.assertFalse(result["m0_homologated"])

    def test_duplicate_with_unobserved_last_record_fails_closed(self):
        packet = fixture()
        duplicate = dict(packet["events"][0], outcome="unobserved")
        packet["events"].append(duplicate)
        result = checker.inspect(packet)
        # Last stage record is not observed; ambiguity is also inconsistent.
        self.assertEqual(result["observed_stages"], 9)
        self.assertEqual(result["classification"], "INCONSISTENT")
        self.assertIn("duplicate_stage_record", result["issues"])
        self.assertFalse(result["m0_homologated"])

    def test_cli_reports_nine_not_ten_and_exits_nonzero(self):
        packet = fixture()
        packet["events"][0]["outcome"] = "unobserved"
        with tempfile.TemporaryDirectory() as temp_dir:
            filename = Path(temp_dir) / "synthetic.json"
            filename.write_text(json.dumps(packet), encoding="utf-8")
            process = subprocess.run(
                [sys.executable, str(SCRIPT), str(filename)],
                capture_output=True, text=True, timeout=10, check=False,
            )
        self.assertEqual(process.returncode, 2)
        self.assertEqual(process.stderr, "")
        result = json.loads(process.stdout)
        self.assertEqual(result["observed_stages"], 9)
        self.assertEqual(result["classification"], "INCOMPLETE")
        self.assertFalse(result["m0_homologated"])


if __name__ == "__main__":
    unittest.main()
