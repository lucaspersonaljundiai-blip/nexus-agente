"""Synthetic, offline characterization. No real patients, network or provider calls."""
import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest

from tools.trinity_v7_trace_check import inspect, main

SHA = "a" * 40
RUN = "synthetic-v7-run"


def event(stage, minute, **extra):
    return dict(stage=stage, run_id=RUN, source_sha=SHA,
                occurred_at_utc=f"2026-11-17T19:{minute:02d}:00-03:00",
                outcome="observed", **extra)


def packet(*events):
    return dict(run_id=RUN, source_sha=SHA, environment="TEST", events=list(events))


def basic():
    return [event("inbound", 0), event("presentation_image", 1),
            event("presentation_text", 2),
            event("presentation_audio", 3, delivery_status="delivered"),
            event("motive_answer", 5), event("visit_answer", 7),
            event("exams_answer", 9, choice="2"),
            event("availability", 10), event("offer", 11),
            event("selection", 12), event("confirmation", 13),
            event("revalidation", 14), event("booking", 15),
            event("calendar_visible", 16), event("patient_confirmation", 17)]


class TraceTests(unittest.TestCase):
    def test_complete_synthetic_packet_not_homologated(self):
        result = inspect(packet(*basic()))
        self.assertEqual(result["classification"], "NO_CONTRADICTION_ON_DECLARED_FIELDS")
        self.assertFalse(result["v7_homologated"])

    def test_empty_trace_is_incomplete_not_success(self):
        result = inspect(packet())
        self.assertEqual(result["classification"], "INCOMPLETE")
        self.assertIn("solo_path_evidence_incomplete", result["missing_evidence"])
        self.assertEqual(result["observed_stages"], 0)
        self.assertFalse(result["v7_homologated"])

    def test_early_stop_after_inbound_is_incomplete(self):
        result = inspect(packet(event("inbound", 0)))
        self.assertEqual(result["classification"], "INCOMPLETE")
        self.assertEqual(result["observed_stages"], 1)

    def test_absent_booking_receipt_is_incomplete(self):
        events = [e for e in basic() if e["stage"] != "booking"]
        result = inspect(packet(*events))
        self.assertEqual(result["classification"], "INCOMPLETE")
        self.assertIn("solo_path_evidence_incomplete", result["missing_evidence"])

    def test_declared_but_not_observed_confirmation_is_incomplete(self):
        events = basic()
        events[10]["outcome"] = "not_observed"
        result = inspect(packet(*events))
        self.assertEqual(result["classification"], "INCOMPLETE")
        self.assertIn("solo_path_evidence_incomplete", result["missing_evidence"])
        self.assertEqual(result["observed_stages"], len(basic()) - 1)

    def test_cli_partial_trace_exits_nonzero_without_echo(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "synthetic.json"
            p.write_text(json.dumps(packet(event("inbound", 0))))
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                status = main([str(p)])
            self.assertEqual(status, 1)
            result = json.loads(out.getvalue())
            self.assertEqual(result["classification"], "INCOMPLETE")
            self.assertFalse(result["v7_homologated"])
            self.assertNotIn(RUN, out.getvalue())

    def test_question_answers_reversed_before_offer(self):
        events = basic()
        events[4] = event("motive_answer", 8)
        events[5] = event("visit_answer", 6)
        result = inspect(packet(*events))
        self.assertEqual(result["classification"], "INCONSISTENT")
        self.assertIn("v7_stage_order_reversed", result["inconsistencies"])

    def test_presentation_precedes_inbound_is_inconsistent(self):
        events = basic()
        events[0] = event("inbound", 4)
        self.assertIn("v7_stage_order_reversed", inspect(packet(*events))["inconsistencies"])

    def test_offer_before_questionnaire(self):
        events = basic()
        events[6] = event("exams_answer", 13, choice="2")
        self.assertIn("offer_precedes_required_step", inspect(packet(*events))["inconsistencies"])

    def test_offer_before_presentation(self):
        events = basic()
        events[2] = event("presentation_text", 13)
        self.assertIn("offer_precedes_required_step", inspect(packet(*events))["inconsistencies"])

    def test_missing_answer_remains_incomplete_not_proved_wrong(self):
        events = [e for e in basic() if e["stage"] != "visit_answer"]
        result = inspect(packet(*events))
        self.assertEqual(result["classification"], "INCOMPLETE")
        self.assertIn("pre_offer_evidence_missing", result["missing_evidence"])

    def test_failed_audio_and_later_step_needs_review(self):
        events = basic()
        events[3]["delivery_status"] = "failed"
        result = inspect(packet(*events))
        self.assertEqual(result["classification"], "REVIEW_REQUIRED")
        self.assertIn("failed_audio_with_later_progress", result["review_flags"])

    def test_accepted_is_not_delivered(self):
        events = basic()
        events[3]["delivery_status"] = "accepted"
        self.assertIn("audio_delivery_unverified", inspect(packet(*events))["review_flags"])

    def test_duplicate_booking_receipt(self):
        events = basic() + [event("booking", 18)]
        self.assertIn("duplicate_stage_record", inspect(packet(*events))["inconsistencies"])

    def test_cross_run_receipt(self):
        events = basic()
        events[0]["run_id"] = "other-run"
        self.assertIn("cross_run_or_source_receipt", inspect(packet(*events))["inconsistencies"])

    def test_offer_before_availability(self):
        events = basic()
        events[7] = event("availability", 12)
        self.assertIn("offer_precedes_availability", inspect(packet(*events))["inconsistencies"])

    def test_conditional_exam_required_when_yes(self):
        events = basic()
        events[6]["choice"] = "1"
        self.assertIn("conditional_question_evidence_missing", inspect(packet(*events))["missing_evidence"])

    def test_reversed_booking_confirmation(self):
        events = basic()
        events[-1] = event("patient_confirmation", 12)
        self.assertIn("booking_sequence_reversed", inspect(packet(*events))["inconsistencies"])

    def test_cli_duplicate_json_key_fails_without_echo(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "sanitized.json"
            p.write_text('{"run_id":"SENSITIVE", "run_id":"different"}')
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                status = main([str(p)])
            self.assertEqual(status, 2)
            self.assertNotIn("SENSITIVE", out.getvalue())

    def test_cli_packet_consistent(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "synthetic.json"
            p.write_text(json.dumps(packet(*basic())))
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(main([str(p)]), 0)

    def test_cli_rejects_oversize(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "oversized.json"
            p.write_text("X" * (256 * 1024 + 1))
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(main([str(p)]), 2)


if __name__ == "__main__":
    unittest.main()
