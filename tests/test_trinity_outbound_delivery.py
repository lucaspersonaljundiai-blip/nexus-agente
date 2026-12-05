"""Offline-only delivery-attestation regressions, entirely synthetic.

A delivery_status field is a *declaration*, not provider-backed proof or M0 approval.
No Meta, Google, PostgreSQL, Render, patients or network calls.
"""
import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest

from tools.trinity_v7_trace_check import inspect, main
from test_trinity_v7_trace_check import basic, packet


OUTBOUND = ("presentation_image", "patient_confirmation")


def trace_with(stage, delivery):
    entries = basic()
    receipt = next(e for e in entries if e["stage"] == stage)
    if delivery is None:
        receipt.pop("delivery_status", None)
    else:
        receipt["delivery_status"] = delivery
    return packet(*entries)


class OutboundDeliveryTests(unittest.TestCase):
    def test_declared_delivered_remains_only_no_contradiction(self):
        result = inspect(packet(*basic()))
        self.assertEqual(result["classification"], "NO_CONTRADICTION_ON_DECLARED_FIELDS")
        self.assertFalse(result["v7_homologated"])

    def test_missing_delivery_status_requires_review(self):
        for stage in OUTBOUND:
            with self.subTest(stage=stage):
                result = inspect(trace_with(stage, None))
                self.assertEqual(result["classification"], "REVIEW_REQUIRED")
                self.assertIn(stage + "_delivery_unverified", result["review_flags"])
                self.assertFalse(result["v7_homologated"])

    def test_accepted_is_not_delivered(self):
        for stage in OUTBOUND:
            with self.subTest(stage=stage):
                result = inspect(trace_with(stage, "accepted"))
                self.assertEqual(result["classification"], "REVIEW_REQUIRED")
                self.assertIn(stage + "_delivery_unverified", result["review_flags"])

    def test_failed_outbound_is_review_not_claimed_provider_incident(self):
        for stage in OUTBOUND:
            with self.subTest(stage=stage):
                result = inspect(trace_with(stage, "failed"))
                self.assertEqual(result["classification"], "REVIEW_REQUIRED")
                self.assertIn(stage + "_delivery_failed", result["review_flags"])

    def test_sent_still_needs_delivery_review(self):
        for stage in OUTBOUND:
            with self.subTest(stage=stage):
                result = inspect(trace_with(stage, "sent"))
                self.assertEqual(result["classification"], "REVIEW_REQUIRED")
                self.assertIn(stage + "_delivery_unverified", result["review_flags"])

    def test_read_is_a_declared_delivery_not_a_provider_proof(self):
        for stage in OUTBOUND:
            with self.subTest(stage=stage):
                result = inspect(trace_with(stage, "read"))
                self.assertEqual(result["classification"], "NO_CONTRADICTION_ON_DECLARED_FIELDS")
                self.assertFalse(result["v7_homologated"])

    def test_invalid_outbound_status_is_inconsistent(self):
        for stage in OUTBOUND:
            with self.subTest(stage=stage):
                result = inspect(trace_with(stage, {"private": "DO_NOT_ECHO"}))
                self.assertEqual(result["classification"], "INCONSISTENT")
                self.assertIn("invalid_outbound_delivery_status", result["inconsistencies"])
                self.assertNotIn("DO_NOT_ECHO", json.dumps(result))

    def test_booking_gap_still_outranks_delivery_warning(self):
        entries = [e for e in basic() if e["stage"] != "booking"]
        next(e for e in entries if e["stage"] == "presentation_image").pop("delivery_status")
        result = inspect(packet(*entries))
        self.assertEqual(result["classification"], "INCOMPLETE")
        self.assertIn("solo_path_evidence_incomplete", result["missing_evidence"])
        self.assertIn("presentation_image_delivery_unverified", result["review_flags"])

    def test_cli_nonzero_without_echo_of_run_or_private_status(self):
        data = trace_with("patient_confirmation", "patient@example.com")
        with tempfile.TemporaryDirectory() as d:
            file = Path(d) / "sanitized.json"
            file.write_text(json.dumps(data), encoding="utf-8")
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                status = main([str(file)])
        self.assertEqual(status, 1)
        self.assertEqual(json.loads(out.getvalue())["classification"], "INCONSISTENT")
        self.assertNotIn(data["run_id"], out.getvalue())
        self.assertNotIn("patient@example.com", out.getvalue())

    def test_cli_missing_image_receipt_is_review_required(self):
        data = trace_with("presentation_image", None)
        with tempfile.TemporaryDirectory() as d:
            file = Path(d) / "sanitized.json"
            file.write_text(json.dumps(data), encoding="utf-8")
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                status = main([str(file)])
        self.assertEqual(status, 1)
        self.assertEqual(json.loads(out.getvalue())["classification"], "REVIEW_REQUIRED")


if __name__ == "__main__":
    unittest.main()
