"""Status taxonomy regression for sanitized, hypothetical WhatsApp audio receipts.

No calls to providers or persistence. Every result remains a declaration, not proof.
"""
import json
import unittest

from tools.trinity_v7_trace_check import AUDIO_STAGES, inspect
from test_trinity_v7_trace_check import basic, event, packet


def trace_with(stage, status):
    rows = basic()
    if stage == "exam_kind_audio":
        # Optional conditional question only exists if exams were answered Yes.
        next(item for item in rows if item["stage"] == "exams_answer")["choice"] = "1"
        rows.extend((event("exam_kind_text", 10),
                     event("exam_kind_audio", 10, delivery_status="delivered"),
                     event("exam_kind_answer", 10, choice="1")))
    row = next(item for item in rows if item["stage"] == stage)
    if status is None:
        row.pop("delivery_status", None)
    else:
        row["delivery_status"] = status
    return packet(*rows)


class AudioReceiptStatusTests(unittest.TestCase):
    def test_audio_stages_all_have_fixtures(self):
        self.assertEqual(
            set(AUDIO_STAGES),
            {"presentation_audio", "motive_audio", "visit_audio", "exams_audio",
             "exam_kind_audio"},
        )
        self.assertTrue((set(AUDIO_STAGES) - {"exam_kind_audio"}).issubset(
            {e["stage"] for e in basic()}))
        self.assertEqual(inspect(trace_with("exam_kind_audio", "delivered"))["classification"],
                         "NO_CONTRADICTION_ON_DECLARED_FIELDS")

    def test_read_or_played_declares_delivery_but_never_homologates(self):
        for stage in sorted(AUDIO_STAGES):
            for status in ("delivered", "read", "played"):
                with self.subTest(stage=stage, status=status):
                    result = inspect(trace_with(stage, status))
                    self.assertEqual(result["classification"], "NO_CONTRADICTION_ON_DECLARED_FIELDS")
                    self.assertNotIn("invalid_audio_delivery_status", result["inconsistencies"])
                    self.assertNotIn("audio_delivery_unverified", result["review_flags"])
                    self.assertFalse(result["v7_homologated"])

    def test_sent_accepted_or_absent_needs_review(self):
        for stage in sorted(AUDIO_STAGES):
            for status in ("sent", "accepted", None):
                with self.subTest(stage=stage, status=status):
                    result = inspect(trace_with(stage, status))
                    self.assertEqual(result["classification"], "REVIEW_REQUIRED")
                    self.assertIn("audio_delivery_unverified", result["review_flags"])
                    self.assertNotIn("invalid_audio_delivery_status", result["inconsistencies"])

    def test_failed_with_later_progress_is_review_flag(self):
        for stage in sorted(AUDIO_STAGES):
            with self.subTest(stage=stage):
                result = inspect(trace_with(stage, "failed"))
                self.assertEqual(result["classification"], "REVIEW_REQUIRED")
                self.assertIn("failed_audio_with_later_progress", result["review_flags"])

    def test_unknown_or_private_status_is_inconsistent_without_echo(self):
        for stage in sorted(AUDIO_STAGES):
            with self.subTest(stage=stage):
                result = inspect(trace_with(stage, {"private": "NEVER-ECHO-ME"}))
                self.assertEqual(result["classification"], "INCONSISTENT")
                self.assertIn("invalid_audio_delivery_status", result["inconsistencies"])
                self.assertNotIn("NEVER-ECHO-ME", json.dumps(result))

    def test_equal_timestamp_later_steps_still_flag_unverified_audio(self):
        # Same-second event timestamps do not erase later declared stages.
        for stage in sorted(AUDIO_STAGES):
            for status in ("sent", "accepted", None):
                with self.subTest(stage=stage, status=status):
                    trace = trace_with(stage, status)
                    for event_row in trace["events"]:
                        event_row["occurred_at_utc"] = "2026-11-17T19:00:00-03:00"
                    result = inspect(trace)
                    self.assertEqual(result["classification"], "REVIEW_REQUIRED")
                    self.assertIn("audio_delivery_unverified", result["review_flags"])
                    self.assertFalse(result["v7_homologated"])

    def test_equal_timestamp_later_steps_still_flag_failed_audio(self):
        for stage in sorted(AUDIO_STAGES):
            with self.subTest(stage=stage):
                trace = trace_with(stage, "failed")
                for event_row in trace["events"]:
                    event_row["occurred_at_utc"] = "2026-11-17T19:00:00-03:00"
                result = inspect(trace)
                self.assertEqual(result["classification"], "REVIEW_REQUIRED")
                self.assertIn("failed_audio_with_later_progress", result["review_flags"])

    def test_missing_booking_outranks_sent_warning(self):
        rows = [row for row in basic() if row["stage"] != "booking"]
        next(row for row in rows if row["stage"] == "presentation_audio")["delivery_status"] = "sent"
        result = inspect(packet(*rows))
        self.assertEqual(result["classification"], "INCOMPLETE")
        self.assertIn("solo_path_evidence_incomplete", result["missing_evidence"])
        self.assertIn("audio_delivery_unverified", result["review_flags"])


if __name__ == "__main__":
    unittest.main()
