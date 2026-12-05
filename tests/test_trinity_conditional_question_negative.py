"""Offline-only regression: conditional exam-kind prompt must match exam answer."""
from datetime import datetime, timedelta, timezone
import unittest

from tools.trinity_v7_trace_check import STAGES, inspect


class ConditionalExamNoRegression(unittest.TestCase):
    def test_complete_fixture_keeps_delivered_closing(self):
        rows = self.trace("2", include_kind=False)["events"]
        closing = next(row for row in rows if row["stage"] == "closing")
        self.assertEqual(closing["delivery_status"], "delivered")

    @staticmethod
    def trace(answer, *, include_kind):
        run, sha = "synthetic-run", "a" * 40
        rows = []
        for i, stage in enumerate(STAGES):
            if not include_kind and stage.startswith("exam_kind_"):
                continue
            item = {"stage": stage, "run_id": run, "source_sha": sha,
                    "occurred_at_utc": (datetime(2026, 11, 17, 19, 0, tzinfo=timezone.utc)
                                         + timedelta(seconds=i)).isoformat(),
                    "outcome": "observed"}
            if stage.endswith("_audio") or stage in ("presentation_image", "patient_confirmation", "closing"):
                item["delivery_status"] = "delivered"
            if stage == "motive_answer":
                item["choice"] = "1"
            elif stage == "visit_answer":
                item["choice"] = "2"
            elif stage == "exams_answer":
                item["choice"] = answer
            elif stage == "exam_kind_answer":
                item["choice"] = "radiografia_ficticia"
            elif stage == "selection":
                item["choice"] = "slot-synthetic"
            elif stage == "confirmation":
                item["choice"] = "confirmar"
            rows.append(item)
        return {"run_id": run, "source_sha": sha, "environment": "TEST", "events": rows}

    def test_no_exams_does_not_require_kind(self):
        result = inspect(self.trace("2", include_kind=False))
        self.assertEqual("NO_CONTRADICTION_ON_DECLARED_FIELDS", result["classification"])

    def test_yes_exams_with_kind_is_valid(self):
        result = inspect(self.trace("sim", include_kind=True))
        self.assertEqual("NO_CONTRADICTION_ON_DECLARED_FIELDS", result["classification"])

    def test_no_exams_with_unexpected_kind_is_inconsistent(self):
        result = inspect(self.trace("2", include_kind=True))
        self.assertEqual("INCONSISTENT", result["classification"])
        self.assertIn("unexpected_conditional_question", result["inconsistencies"])

    def test_unsure_exams_with_unexpected_kind_is_inconsistent(self):
        for choice in ("3", "nao_sei", "não sei"):
            with self.subTest(choice=choice):
                result = inspect(self.trace(choice, include_kind=True))
                self.assertEqual("INCONSISTENT", result["classification"])
                self.assertIn("unexpected_conditional_question", result["inconsistencies"])


if __name__ == "__main__":
    unittest.main()
