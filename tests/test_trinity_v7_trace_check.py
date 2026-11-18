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
    return [event("inbound", 0), event("presentation_image", 1, delivery_status="delivered"),
            event("presentation_text", 2),
            event("presentation_audio", 3, delivery_status="delivered"),
            event("motive_answer", 5, choice="1"), event("visit_answer", 7, choice="2"),
            event("exams_answer", 9, choice="2"),
            event("availability", 10), event("offer", 11),
            event("selection", 12, choice="slot-a"), event("confirmation", 13, choice="confirmar"),
            event("revalidation", 14), event("booking", 15),
            event("calendar_visible", 16), event("patient_confirmation", 17, delivery_status="delivered"),
            # V7 solo requires both text and audio for each question before its answer.
            # Appended after legacy positions to keep historic fixture indices stable.
            event("motive_text", 4), event("motive_audio", 4, delivery_status="delivered"),
            event("visit_text", 6), event("visit_audio", 6, delivery_status="delivered"),
            event("exams_text", 8), event("exams_audio", 8, delivery_status="delivered"),
            event("closing", 18, delivery_status="delivered")]


class TraceTests(unittest.TestCase):
    def test_complete_synthetic_packet_not_homologated(self):
        result = inspect(packet(*basic()))
        self.assertEqual(result["classification"], "NO_CONTRADICTION_ON_DECLARED_FIELDS")
        self.assertFalse(result["v7_homologated"])

    def test_answers_without_question_prompts_cannot_be_green(self):
        # Regression: all answers exist, but the user was never shown/heard questions.
        missing = {"motive_text", "motive_audio", "visit_text", "visit_audio",
                   "exams_text", "exams_audio"}
        legacy = [e for e in basic() if e["stage"] not in missing]
        result = inspect(packet(*legacy))
        self.assertEqual(result["classification"], "INCOMPLETE")
        self.assertIn("solo_path_evidence_incomplete", result["missing_evidence"])
        self.assertEqual(result["observed_stages"], 16)
        self.assertFalse(result["v7_homologated"])

    def test_each_missing_question_prompt_is_incomplete(self):
        for stage in ("motive_text", "motive_audio", "visit_text", "visit_audio",
                      "exams_text", "exams_audio"):
            with self.subTest(stage=stage):
                partial = [e for e in basic() if e["stage"] != stage]
                result = inspect(packet(*partial))
                self.assertEqual(result["classification"], "INCOMPLETE")
                self.assertIn("solo_path_evidence_incomplete", result["missing_evidence"])

    def test_declared_but_unobserved_question_audio_is_incomplete(self):
        entries = basic()
        next(e for e in entries if e["stage"] == "visit_audio")["outcome"] = "not_observed"
        self.assertEqual(inspect(packet(*entries))["classification"], "INCOMPLETE")

    def test_cli_missing_question_prompt_nonzero_no_private_values(self):
        entries = [e for e in basic() if e["stage"] != "motive_text"]
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "sanitized.json"
            p.write_text(json.dumps(packet(*entries)))
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                exit_code = main([str(p)])
            self.assertEqual(exit_code, 1)
            self.assertEqual(json.loads(out.getvalue())["classification"], "INCOMPLETE")
            self.assertNotIn(RUN, out.getvalue())

    def test_missing_closing_after_confirmation_is_incomplete(self):
        rows = [row for row in basic() if row["stage"] != "closing"]
        result = inspect(packet(*rows))
        self.assertEqual(result["classification"], "INCOMPLETE")
        self.assertIn("solo_path_evidence_incomplete", result["missing_evidence"])
        self.assertFalse(result["v7_homologated"])

    def test_unobserved_closing_is_incomplete(self):
        rows = basic()
        next(row for row in rows if row["stage"] == "closing")["outcome"] = "not_observed"
        result = inspect(packet(*rows))
        self.assertEqual(result["classification"], "INCOMPLETE")
        self.assertIn("solo_path_evidence_incomplete", result["missing_evidence"])

    def test_closing_send_without_delivery_requires_review(self):
        for status in ("sent", "accepted", None):
            with self.subTest(status=status):
                rows = basic()
                closing = next(row for row in rows if row["stage"] == "closing")
                if status is None:
                    closing.pop("delivery_status", None)
                else:
                    closing["delivery_status"] = status
                result = inspect(packet(*rows))
                self.assertEqual(result["classification"], "REVIEW_REQUIRED")
                self.assertIn("closing_delivery_unverified", result["review_flags"])
                self.assertFalse(result["v7_homologated"])

    def test_closing_failed_delivery_requires_review(self):
        rows = basic()
        next(row for row in rows if row["stage"] == "closing")["delivery_status"] = "failed"
        result = inspect(packet(*rows))
        self.assertEqual(result["classification"], "REVIEW_REQUIRED")
        self.assertIn("closing_delivery_failed", result["review_flags"])

    def test_closing_delivery_declarations_are_not_homologation(self):
        for status in ("delivered", "read"):
            with self.subTest(status=status):
                rows = basic()
                next(row for row in rows if row["stage"] == "closing")["delivery_status"] = status
                result = inspect(packet(*rows))
                self.assertEqual(result["classification"], "NO_CONTRADICTION_ON_DECLARED_FIELDS")
                self.assertFalse(result["v7_homologated"])

    def test_closing_before_patient_confirmation_is_inconsistent(self):
        rows = basic()
        next(row for row in rows if row["stage"] == "closing")["occurred_at_utc"] = (
            "2026-11-17T19:16:00-03:00")
        result = inspect(packet(*rows))
        self.assertEqual(result["classification"], "INCONSISTENT")
        self.assertIn("booking_sequence_reversed", result["inconsistencies"])

    def test_invalid_closing_status_is_inconsistent(self):
        rows = basic()
        next(row for row in rows if row["stage"] == "closing")["delivery_status"] = "unverified_future_status"
        result = inspect(packet(*rows))
        self.assertEqual(result["classification"], "INCONSISTENT")
        self.assertIn("invalid_outbound_delivery_status", result["inconsistencies"])

    def test_cli_missing_closing_nonzero_without_private_echo(self):
        rows = [row for row in basic() if row["stage"] != "closing"]
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "sanitized.json"
            p.write_text(json.dumps(packet(*rows)))
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                exit_code = main([str(p)])
            self.assertEqual(exit_code, 1)
            self.assertEqual(json.loads(out.getvalue())["classification"], "INCOMPLETE")
            self.assertNotIn(RUN, out.getvalue())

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

    def test_conditional_exam_answer_without_question_prompts_is_incomplete(self):
        entries = basic() + [event("exam_kind_answer", 10)]
        next(e for e in entries if e["stage"] == "exams_answer")["choice"] = "1"
        result = inspect(packet(*entries))
        self.assertEqual(result["classification"], "INCOMPLETE")
        self.assertIn("conditional_question_evidence_missing", result["missing_evidence"])

    def test_conditional_exam_complete_question_and_answer(self):
        entries = basic() + [event("exam_kind_text", 10),
                             event("exam_kind_audio", 10, delivery_status="delivered"),
                             event("exam_kind_answer", 10, choice="1")]
        next(e for e in entries if e["stage"] == "exams_answer")["choice"] = "yes"
        result = inspect(packet(*entries))
        self.assertEqual(result["classification"], "NO_CONTRADICTION_ON_DECLARED_FIELDS")
        self.assertFalse(result["v7_homologated"])

    def test_conditional_exam_prompt_after_offer_is_inconsistent(self):
        entries = basic() + [event("exam_kind_text", 12),
                             event("exam_kind_audio", 10, delivery_status="delivered"),
                             event("exam_kind_answer", 10)]
        next(e for e in entries if e["stage"] == "exams_answer")["choice"] = "1"
        self.assertIn("offer_precedes_required_step", inspect(packet(*entries))["inconsistencies"])

    def test_reversed_booking_confirmation(self):
        events = basic()
        events[next(i for i, e in enumerate(events) if e["stage"] == "patient_confirmation")] = event("patient_confirmation", 12)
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


class ChoiceEvidenceTests(unittest.TestCase):
    """Choice evidence is not implied by a timestamp or an observed marker."""

    @staticmethod
    def with_choice(stage, choice):
        entries = basic()
        event_record = next(row for row in entries if row["stage"] == stage)
        if choice is None:
            event_record.pop("choice", None)
        else:
            event_record["choice"] = choice
        return packet(*entries)

    def test_missing_motive_choice_is_incomplete(self):
        result = inspect(self.with_choice("motive_answer", None))
        self.assertEqual(result["classification"], "INCOMPLETE")
        self.assertIn("motive_answer_choice_missing_or_invalid", result["missing_evidence"])

    def test_missing_visit_choice_is_incomplete(self):
        result = inspect(self.with_choice("visit_answer", None))
        self.assertEqual(result["classification"], "INCOMPLETE")
        self.assertIn("visit_answer_choice_missing_or_invalid", result["missing_evidence"])

    def test_invalid_motive_and_visit_choices_are_incomplete(self):
        for stage, choice in (("motive_answer", "unknown"), ("visit_answer", "3"),
                              ("motive_answer", 1), ("visit_answer", "")):
            with self.subTest(stage=stage, choice_type=type(choice).__name__):
                result = inspect(self.with_choice(stage, choice))
                self.assertEqual(result["classification"], "INCOMPLETE")
                self.assertIn(stage + "_choice_missing_or_invalid", result["missing_evidence"])

    def test_canonical_persisted_motive_and_visit_choices(self):
        entries = basic()
        next(e for e in entries if e["stage"] == "motive_answer")["choice"] = "avaliacao_ficticia"
        next(e for e in entries if e["stage"] == "visit_answer")["choice"] = "retorno"
        self.assertEqual(inspect(packet(*entries))["classification"],
                         "NO_CONTRADICTION_ON_DECLARED_FIELDS")

    def test_canonical_exams_not_sure_is_accepted(self):
        entries = basic()
        next(e for e in entries if e["stage"] == "exams_answer")["choice"] = "nao_sei"
        self.assertEqual(inspect(packet(*entries))["classification"],
                         "NO_CONTRADICTION_ON_DECLARED_FIELDS")

    def test_canonical_exam_kind_is_accepted(self):
        entries = basic() + [event("exam_kind_text", 10),
                             event("exam_kind_audio", 10, delivery_status="delivered"),
                             event("exam_kind_answer", 10, choice="radiografia_ficticia")]
        next(e for e in entries if e["stage"] == "exams_answer")["choice"] = "sim"
        self.assertEqual(inspect(packet(*entries))["classification"],
                         "NO_CONTRADICTION_ON_DECLARED_FIELDS")

    def test_selection_rejects_unsanitized_choice_without_echo(self):
        # Sanitized button-code evidence must not accept free text or PII.
        for choice in ("patient@example.com", "hora 14:00", "🦷", "x" * 129):
            with self.subTest(choice_type=type(choice).__name__, length=len(choice)):
                result = inspect(self.with_choice("selection", choice))
                self.assertEqual(result["classification"], "INCOMPLETE")
                self.assertIn("selection_choice_missing_or_invalid",
                              result["missing_evidence"])
                self.assertNotIn(choice, json.dumps(result))
                self.assertFalse(result["v7_homologated"])

    def test_selection_accepts_opaque_sanitized_button_codes(self):
        for choice in ("slot-a", "slot_button_2", "X" * 128):
            with self.subTest(length=len(choice)):
                result = inspect(self.with_choice("selection", choice))
                self.assertEqual(result["classification"],
                                 "NO_CONTRADICTION_ON_DECLARED_FIELDS")
                self.assertFalse(result["v7_homologated"])

    def test_cli_missing_choice_exits_nonzero_without_private_echo(self):
        entries = basic()
        next(e for e in entries if e["stage"] == "visit_answer").pop("choice")
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "synthetic.json"
            p.write_text(json.dumps(packet(*entries)))
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                status = main([str(p)])
            self.assertEqual(status, 1)
            self.assertIn("visit_answer_choice_missing_or_invalid",
                          json.loads(out.getvalue())["missing_evidence"])
            self.assertNotIn(RUN, out.getvalue())



class DeepJsonInputTests(unittest.TestCase):
    def test_cli_nested_json_is_invalid_input_without_echo(self):
        # ~24 KiB of syntactically valid JSON can trigger the CPython JSON
        # recursion limit, despite being below MAX_BYTES. Never print input.
        canary = "FICTIONAL_PRIVATE_CANARY"
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "synthetic.json"
            path.write_text("[" * 12000 + json.dumps(canary) + "]" * 12000,
                            encoding="utf-8")
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                rc = main([str(path)])
        self.assertEqual(rc, 2)
        self.assertEqual(json.loads(output.getvalue()),
                         {"classification": "INVALID_INPUT",
                          "reason": "RecursionError", "v7_homologated": False})
        self.assertNotIn(canary, output.getvalue())


if __name__ == "__main__":
    unittest.main()
