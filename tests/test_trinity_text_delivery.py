"""Offline synthetic regression of explicitly declared text transport states.

No patient data, provider calls or runtime gate. Delivery claims are unauthenticated.
"""
import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest

from tools.trinity_v7_trace_check import inspect, main
from test_trinity_v7_trace_check import basic, event, packet

TEXT_STAGES = ("presentation_text", "motive_text", "visit_text",
               "exams_text", "exam_kind_text")


def complete_rows(stage):
    rows = basic()
    if stage == "exam_kind_text":
        next(row for row in rows if row["stage"] == "exams_answer")["choice"] = "1"
        rows += [event("exam_kind_text", 10),
                 event("exam_kind_audio", 10, delivery_status="delivered"),
                 event("exam_kind_answer", 10, choice="radiografia_ficticia")]
    return rows


def with_status(stage, status):
    rows = complete_rows(stage)
    next(row for row in rows if row["stage"] == stage)["delivery_status"] = status
    return rows


class TextDeliveryTests(unittest.TestCase):
    def test_legacy_absent_text_status_is_neutral_not_homologation(self):
        for stage in TEXT_STAGES:
            with self.subTest(stage=stage):
                result = inspect(packet(*complete_rows(stage)))
                self.assertEqual(result["classification"],
                                 "NO_CONTRADICTION_ON_DECLARED_FIELDS")
                self.assertEqual(result["review_flags"], [])
                self.assertFalse(result["v7_homologated"])

    def test_failed_text_claim_requires_review_each_stage(self):
        for stage in TEXT_STAGES:
            with self.subTest(stage=stage):
                result = inspect(packet(*with_status(stage, "failed")))
                self.assertEqual(result["classification"], "REVIEW_REQUIRED")
                self.assertIn(stage + "_delivery_failed", result["review_flags"])

    def test_sent_and_accepted_text_do_not_prove_delivery(self):
        for stage in TEXT_STAGES:
            for status in ("sent", "accepted"):
                with self.subTest(stage=stage, status=status):
                    result = inspect(packet(*with_status(stage, status)))
                    self.assertEqual(result["classification"], "REVIEW_REQUIRED")
                    self.assertIn(stage + "_delivery_unverified", result["review_flags"])
                    self.assertFalse(result["v7_homologated"])

    def test_delivered_and_read_are_only_declarations(self):
        for stage in TEXT_STAGES:
            for status in ("delivered", "read"):
                with self.subTest(stage=stage, status=status):
                    result = inspect(packet(*with_status(stage, status)))
                    self.assertEqual(result["classification"],
                                     "NO_CONTRADICTION_ON_DECLARED_FIELDS")
                    self.assertFalse(result["v7_homologated"])

    def test_invalid_text_status_never_echoes_untrusted_content(self):
        sentinel = "patient@example.com"
        for stage in TEXT_STAGES:
            with self.subTest(stage=stage):
                result = inspect(packet(*with_status(stage, sentinel)))
                self.assertEqual(result["classification"], "INCONSISTENT")
                self.assertIn("invalid_text_delivery_status", result["inconsistencies"])
                self.assertNotIn(sentinel, json.dumps(result))
                self.assertFalse(result["v7_homologated"])

    def test_missing_booking_outranks_explicit_failed_text(self):
        rows = [row for row in with_status("motive_text", "failed")
                if row["stage"] != "booking"]
        result = inspect(packet(*rows))
        self.assertEqual(result["classification"], "INCOMPLETE")
        self.assertIn("solo_path_evidence_incomplete", result["missing_evidence"])
        self.assertIn("motive_text_delivery_failed", result["review_flags"])

    def test_cli_reports_failed_text_without_echo_or_success_exit(self):
        rows = with_status("motive_text", "failed")
        next(row for row in rows if row["stage"] == "motive_text")["opaque_note"] = (
            "patient@example.com")
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "synthetic.json"
            source.write_text(json.dumps(packet(*rows)), encoding="utf-8")
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                exit_code = main([str(source)])
        result = json.loads(output.getvalue())
        self.assertEqual(exit_code, 1)
        self.assertEqual(result["classification"], "REVIEW_REQUIRED")
        self.assertIn("motive_text_delivery_failed", result["review_flags"])
        self.assertNotIn("patient@example.com", output.getvalue())
        self.assertFalse(result["v7_homologated"])


if __name__ == "__main__":
    unittest.main()
