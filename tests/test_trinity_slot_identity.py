"""Synthetic contract tests only: no provider, customer data or network requests."""
import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest

from tools.trinity_v7_trace_check import STAGES, inspect, main

RUN = "synthetic-trinity-slot-run"
SHA = "a" * 40
SLOT_STAGES = ("offer", "selection", "confirmation", "revalidation",
               "booking", "calendar_visible")


def trace(refs=None):
    refs = {} if refs is None else refs
    events = []
    for i, stage in enumerate(STAGES):
        if stage.startswith("exam_kind_"):
            continue
        event = {
            "stage": stage, "run_id": RUN, "source_sha": SHA,
            "occurred_at_utc": f"2026-11-18T04:00:{i:02d}Z",
            "outcome": "observed",
        }
        if stage.endswith("_audio") or stage in ("presentation_image", "patient_confirmation", "closing"):
            event["delivery_status"] = "delivered"
        if stage in ("motive_answer", "visit_answer", "exams_answer"):
            event["choice"] = "2"
        if stage == "selection":
            event["choice"] = "slot-button-1"
        if stage == "confirmation":
            event["choice"] = "confirmar"
        if stage in refs:
            event["slot_ref"] = refs[stage]
        events.append(event)
    return {"environment": "TEST", "run_id": RUN, "source_sha": SHA, "events": events}


class SlotIdentityTests(unittest.TestCase):
    def test_complete_fixture_keeps_delivered_closing(self):
        rows = trace()["events"]
        closing = next(row for row in rows if row["stage"] == "closing")
        self.assertEqual(closing["delivery_status"], "delivered")

    def test_missing_refs_are_unattested_not_e2e_proof(self):
        result = inspect(trace())
        self.assertEqual(result["classification"], "NO_CONTRADICTION_ON_DECLARED_FIELDS")
        self.assertEqual(result["slot_identity_check"], "NOT_ATTESTED")
        self.assertFalse(result["v7_homologated"])

    def test_all_matching_refs_are_only_declared_match(self):
        result = inspect(trace({stage: "opaque_test_slot_1" for stage in SLOT_STAGES}))
        self.assertEqual(result["slot_identity_check"], "MATCHED_DECLARATIONS")
        self.assertEqual(result["classification"], "NO_CONTRADICTION_ON_DECLARED_FIELDS")
        self.assertFalse(result["v7_homologated"])

    def test_mismatched_booking_ref_is_inconsistent(self):
        refs = {stage: "opaque_test_slot_1" for stage in SLOT_STAGES}
        refs["booking"] = "opaque_test_slot_2"
        result = inspect(trace(refs))
        self.assertEqual(result["slot_identity_check"], "MISMATCH")
        self.assertEqual(result["classification"], "INCONSISTENT")
        self.assertIn("slot_identity_mismatch", result["inconsistencies"])

    def test_partial_attestation_is_incomplete(self):
        result = inspect(trace({"offer": "opaque_test_slot_1"}))
        self.assertEqual(result["slot_identity_check"], "PARTIAL")
        self.assertEqual(result["classification"], "INCOMPLETE")
        self.assertIn("slot_correlation_evidence_incomplete", result["missing_evidence"])

    def test_malformed_ref_is_incomplete_without_echo(self):
        refs = {stage: "opaque_test_slot_1" for stage in SLOT_STAGES}
        refs["booking"] = {"private": "DO_NOT_ECHO"}
        result = inspect(trace(refs))
        self.assertEqual(result["slot_identity_check"], "PARTIAL")
        self.assertEqual(result["classification"], "INCOMPLETE")
        self.assertNotIn("DO_NOT_ECHO", json.dumps(result))

    def test_bad_character_is_not_trusted(self):
        refs = {stage: "opaque_test_slot_1" for stage in SLOT_STAGES}
        refs["booking"] = "patient@example.com"
        self.assertEqual(inspect(trace(refs))["slot_identity_check"], "PARTIAL")

    def test_conflicting_partial_is_still_mismatch(self):
        result = inspect(trace({"offer": "opaque_test_slot_1",
                                "selection": "opaque_test_slot_2"}))
        self.assertEqual(result["slot_identity_check"], "MISMATCH")
        self.assertEqual(result["classification"], "INCONSISTENT")

    def test_unobserved_ref_cannot_prove_match(self):
        data = trace({stage: "opaque_test_slot_1" for stage in SLOT_STAGES})
        next(e for e in data["events"] if e["stage"] == "booking")["outcome"] = "not_observed"
        result = inspect(data)
        self.assertEqual(result["slot_identity_check"], "PARTIAL")
        self.assertEqual(result["classification"], "INCOMPLETE")

    def test_cli_mismatch_nonzero_and_no_raw_token(self):
        refs = {stage: "opaque_test_slot_1" for stage in SLOT_STAGES}
        refs["booking"] = "opaque_secret_test_slot_2"
        with tempfile.TemporaryDirectory() as d:
            file = Path(d) / "sanitized.json"
            file.write_text(json.dumps(trace(refs)), encoding="utf-8")
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                status = main([str(file)])
        self.assertEqual(status, 1)
        self.assertEqual(json.loads(out.getvalue())["classification"], "INCONSISTENT")
        self.assertNotIn("opaque_secret_test_slot_2", out.getvalue())
        self.assertNotIn(RUN, out.getvalue())


if __name__ == "__main__":
    unittest.main()
