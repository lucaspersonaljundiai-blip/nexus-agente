"""Offline regression: missing required receipts outrank non-fatal audio warnings.

No providers, patients, credentials or network activity. The fixtures are fictional.
"""
import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest

from tools.trinity_v7_trace_check import inspect, main
from test_trinity_v7_trace_check import basic, event, packet


class IncompleteEvidencePriorityTests(unittest.TestCase):
    @staticmethod
    def _partial_with_warning(delivery_status="accepted"):
        events = [e for e in basic() if e["stage"] != "booking"]
        next(e for e in events if e["stage"] == "presentation_audio")["delivery_status"] = delivery_status
        return packet(*events)

    def test_accepted_audio_does_not_mask_missing_booking(self):
        result = inspect(self._partial_with_warning())
        self.assertEqual(result["classification"], "INCOMPLETE")
        self.assertIn("solo_path_evidence_incomplete", result["missing_evidence"])
        self.assertIn("audio_delivery_unverified", result["review_flags"])
        self.assertFalse(result["v7_homologated"])

    def test_failed_audio_does_not_mask_missing_booking(self):
        result = inspect(self._partial_with_warning("failed"))
        self.assertEqual(result["classification"], "INCOMPLETE")
        self.assertIn("failed_audio_with_later_progress", result["review_flags"])
        self.assertIn("solo_path_evidence_incomplete", result["missing_evidence"])

    def test_warning_alone_is_still_review_required(self):
        events = basic()
        next(e for e in events if e["stage"] == "presentation_audio")["delivery_status"] = "accepted"
        result = inspect(packet(*events))
        self.assertEqual(result["classification"], "REVIEW_REQUIRED")
        self.assertNotIn("solo_path_evidence_incomplete", result["missing_evidence"])

    def test_inconsistent_receipt_takes_priority_over_missing_and_review(self):
        data = self._partial_with_warning()
        data["events"].append(event("offer", 18))
        result = inspect(data)
        self.assertEqual(result["classification"], "INCONSISTENT")
        self.assertIn("duplicate_stage_record", result["inconsistencies"])
        self.assertIn("audio_delivery_unverified", result["review_flags"])
        self.assertIn("solo_path_evidence_incomplete", result["missing_evidence"])

    def test_cli_incomplete_warning_nonzero_and_private_ids_not_echoed(self):
        data = self._partial_with_warning()
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder) / "synthetic.json"
            file.write_text(json.dumps(data), encoding="utf-8")
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                status = main([str(file)])
        self.assertEqual(status, 1)
        self.assertEqual(json.loads(out.getvalue())["classification"], "INCOMPLETE")
        self.assertNotIn(data["run_id"], out.getvalue())


if __name__ == "__main__":
    unittest.main()
