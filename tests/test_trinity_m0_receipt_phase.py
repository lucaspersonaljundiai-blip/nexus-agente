"""Synthetic-only regression for V6 claim vs final confirmed receipt chronology.

No provider, network, Render, SQL or patient access.
"""
from datetime import datetime, timedelta, timezone
import importlib.util
from pathlib import Path
import unittest

MODULE = Path(__file__).resolve().parents[1] / "tools" / "trinity_m0_receipt_sanity.py"
spec = importlib.util.spec_from_file_location("trinity_phase_checker", MODULE)
checker = importlib.util.module_from_spec(spec)
spec.loader.exec_module(checker)
ORIGIN = datetime(2026, 11, 16, 14, 0, tzinfo=timezone.utc)


def at(seconds):
    return (ORIGIN + timedelta(seconds=seconds)).isoformat()


def packet():
    stages = checker.STAGES
    events = []
    for n, stage in enumerate(stages):
        event = {
            "stage": stage,
            "run_id": "synthetic-v6",
            "source_sha": "c" * 40,
            "outcome": "observed",
            "occurred_at_utc": at(n * 30),
            "receipt_url": "https://github.com/example/review/issues/47#issuecomment-1",
        }
        if stage in checker.DECISION_STAGES:
            event.update(offer_ref="example-offer", slot_ref="example-slot")
        if stage == "offer":
            event.update(ttl_seconds=300, expires_at_utc=at(390))
        events.append(event)
    return {"run_id": "synthetic-v6", "source_sha": "c" * 40,
            "environment": "TEST", "events": events}


def stage(packet, name):
    return next(event for event in packet["events"] if event["stage"] == name)


class BookingCommitPhaseTest(unittest.TestCase):
    def test_legacy_claim_order_remains_reviewable(self):
        result = checker.inspect(packet())
        self.assertEqual(result["classification"], "CONSISTENT_FOR_HUMAN_REVIEW")
        self.assertFalse(result["m0_homologated"])

    def test_final_commit_after_google_readback_and_ttl_is_not_false_inconsistent(self):
        p = packet()
        stage(p, "booking_commit").update(
            commit_phase="final_confirmed", occurred_at_utc=at(420))
        stage(p, "calendar_event_visible")["occurred_at_utc"] = at(400)
        stage(p, "patient_confirmation")["occurred_at_utc"] = at(450)
        result = checker.inspect(p)
        self.assertEqual(result["classification"], "CONSISTENT_FOR_HUMAN_REVIEW")
        self.assertFalse(result["m0_homologated"])

    def test_final_commit_before_later_visibility_also_reviewable(self):
        p = packet()
        stage(p, "booking_commit").update(
            commit_phase="final_confirmed", occurred_at_utc=at(400))
        stage(p, "calendar_event_visible")["occurred_at_utc"] = at(420)
        stage(p, "patient_confirmation")["occurred_at_utc"] = at(440)
        self.assertEqual(checker.inspect(p)["classification"],
                         "CONSISTENT_FOR_HUMAN_REVIEW")

    def test_final_receipt_never_excuses_expired_second_click(self):
        p = packet()
        stage(p, "confirmation")["occurred_at_utc"] = at(400)
        stage(p, "revalidation")["occurred_at_utc"] = at(410)
        stage(p, "booking_commit").update(
            commit_phase="final_confirmed", occurred_at_utc=at(430))
        stage(p, "calendar_event_visible")["occurred_at_utc"] = at(420)
        stage(p, "patient_confirmation")["occurred_at_utc"] = at(440)
        result = checker.inspect(p)
        self.assertEqual(result["classification"], "INCONSISTENT")
        self.assertIn("confirmation_at_or_after_expiry", result["issues"])

    def test_final_receipt_before_revalidation_is_inconsistent(self):
        p = packet()
        stage(p, "booking_commit").update(
            commit_phase="final_confirmed", occurred_at_utc=at(170))
        result = checker.inspect(p)
        self.assertEqual(result["classification"], "INCONSISTENT")
        self.assertIn("nonmonotonic_m0_stage_sequence", result["issues"])

    def test_claim_after_expiry_remains_rejected(self):
        p = packet()
        stage(p, "booking_commit")["occurred_at_utc"] = at(420)
        stage(p, "calendar_event_visible")["occurred_at_utc"] = at(430)
        stage(p, "patient_confirmation")["occurred_at_utc"] = at(440)
        result = checker.inspect(p)
        self.assertEqual(result["classification"], "INCONSISTENT")
        self.assertIn("booking_commit_at_or_after_expiry", result["issues"])

    def test_invalid_phase_stays_incomplete(self):
        p = packet()
        stage(p, "booking_commit")["commit_phase"] = "unknown"
        result = checker.inspect(p)
        self.assertEqual(result["classification"], "INCOMPLETE")
        self.assertIn("invalid_booking_commit_phase", result["issues"])


if __name__ == "__main__":
    unittest.main()
