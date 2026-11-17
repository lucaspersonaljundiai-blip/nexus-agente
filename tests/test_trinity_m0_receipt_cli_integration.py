"""Real subprocess/JSON CLI regression checks using fabricated M0 evidence only.

No network, providers, patient data or START. Never treats CLI PASS as M0.
"""
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / "tools/trinity_m0_receipt_sanity.py"
STAGES = ("inbound", "briefing", "calendar_read", "offer", "selection",
          "confirmation", "revalidation", "booking_commit",
          "calendar_event_visible", "patient_confirmation")
BASE = datetime(2026, 11, 17, 4, 0, tzinfo=timezone.utc)
SECRET = "FAKE_SECRET_MUST_NOT_APPEAR"


def at(seconds):
    return (BASE + timedelta(seconds=seconds)).isoformat()


def packet():
    events = []
    for n, stage in enumerate(STAGES):
        e = dict(stage=stage, run_id="fake-run", source_sha="a" * 40,
                 occurred_at_utc=at(n * 15), outcome="observed",
                 receipt_url="https://example.invalid/sanitized")
        if stage in ("offer", "selection", "confirmation"):
            e.update(offer_ref="fake-offer", slot_ref="fake-slot")
        if stage == "offer":
            e.update(ttl_seconds=300, expires_at_utc=at(345))
        events.append(e)
    return dict(run_id="fake-run", source_sha="a" * 40,
                environment="TEST", events=events)


def stage(p, name):
    return next(e for e in p["events"] if e["stage"] == name)


class ReceiptCLIIntegration(unittest.TestCase):
    def run_cli(self, raw):
        with tempfile.TemporaryDirectory() as temp:
            filename = Path(temp) / "fixture.json"
            filename.write_text(raw, encoding="utf-8")
            result = subprocess.run([sys.executable, str(SCRIPT), str(filename)],
                                    capture_output=True, text=True, timeout=10)
        self.assertEqual(result.stderr, "")
        self.assertNotIn(SECRET, result.stdout)
        parsed = json.loads(result.stdout)
        self.assertFalse(parsed["m0_homologated"])
        self.assertEqual(parsed["scope"], "offline_consistency_only")
        return result.returncode, parsed

    def test_complete_packet_remains_review_only(self):
        code, outcome = self.run_cli(json.dumps(packet()))
        self.assertEqual(code, 0)
        self.assertEqual(outcome["classification"], "CONSISTENT_FOR_HUMAN_REVIEW")

    def test_duplicated_decoded_key_rejected_at_file_boundary(self):
        raw = json.dumps(packet()).replace('"run_id": "fake-run"',
            '"run_id": "fake-run", "run\\u005fid": "' + SECRET + '"', 1)
        code, outcome = self.run_cli(raw)
        self.assertEqual(code, 2)
        self.assertEqual(outcome["issues"], ["unreadable_or_invalid_json"])

    def test_nonstandard_numeric_literals_rejected_at_file_boundary(self):
        for literal in ("NaN", "Infinity", "-Infinity"):
            with self.subTest(literal=literal):
                raw = json.dumps(packet())[:-1] + ', "unused": ' + literal + '}'
                code, outcome = self.run_cli(raw)
                self.assertEqual(code, 2)
                self.assertEqual(outcome["issues"], ["unreadable_or_invalid_json"])

    def test_confirmation_at_expiry_is_not_reviewable(self):
        p = packet()
        stage(p, "confirmation")["occurred_at_utc"] = at(345)
        code, outcome = self.run_cli(json.dumps(p))
        self.assertEqual(code, 2)
        self.assertIn("confirmation_at_or_after_expiry", outcome["issues"])

    def test_cross_operation_is_not_reviewable(self):
        p = packet()
        stage(p, "booking_commit")["operation_ref"] = "first"
        stage(p, "patient_confirmation")["operation_ref"] = "other"
        code, outcome = self.run_cli(json.dumps(p))
        self.assertEqual(code, 2)
        self.assertIn("cross_operation_evidence", outcome["issues"])

    def test_final_booking_after_ttl_is_not_claim_expiry_failure(self):
        p = packet()
        stage(p, "booking_commit").update(commit_phase="final_confirmed", occurred_at_utc=at(400))
        stage(p, "calendar_event_visible")["occurred_at_utc"] = at(390)
        stage(p, "patient_confirmation")["occurred_at_utc"] = at(420)
        code, outcome = self.run_cli(json.dumps(p))
        self.assertEqual(code, 0)
        self.assertEqual(outcome["classification"], "CONSISTENT_FOR_HUMAN_REVIEW")

    def test_exact_one_mib_packet_remains_parseable(self):
        p = json.dumps(packet())
        prefix = p[:-1] + ', "padding": "'
        suffix = '"}'
        count = 1024 * 1024 - len(prefix.encode("utf-8")) - len(suffix.encode("utf-8"))
        raw = prefix + "x" * count + suffix
        self.assertEqual(len(raw.encode("utf-8")), 1024 * 1024)
        code, outcome = self.run_cli(raw)
        self.assertEqual(code, 0)
        self.assertEqual(outcome["classification"], "CONSISTENT_FOR_HUMAN_REVIEW")

    def test_over_one_mib_packet_rejected_without_echo(self):
        raw = json.dumps(packet())[:-1] + ', "padding": "' + SECRET + (
            "x" * (1024 * 1024)) + '"}'
        self.assertGreater(len(raw.encode("utf-8")), 1024 * 1024)
        code, outcome = self.run_cli(raw)
        self.assertEqual(code, 2)
        self.assertEqual(outcome["issues"], ["unreadable_or_invalid_json"])

    def test_explicit_post_decision_slot_or_offer_drift_is_inconsistent(self):
        # Legacy packets may omit these refs; when present they must not
        # contradict the offer originally selected and confirmed.
        for downstream in ("revalidation", "booking_commit",
                           "calendar_event_visible", "patient_confirmation"):
            for ref_field in ("offer_ref", "slot_ref"):
                with self.subTest(stage=downstream, field=ref_field):
                    p = packet()
                    stage(p, downstream)[ref_field] = "different-fake-ref"
                    code, outcome = self.run_cli(json.dumps(p))
                    self.assertEqual(code, 2)
                    self.assertIn("offer_or_slot_changed_after_confirmation",
                                  outcome["issues"])

    def test_matching_post_decision_refs_and_legacy_absence_remain_reviewable(self):
        for with_refs in (False, True):
            with self.subTest(with_refs=with_refs):
                p = packet()
                if with_refs:
                    for downstream in ("revalidation", "booking_commit",
                                       "calendar_event_visible", "patient_confirmation"):
                        stage(p, downstream).update(
                            offer_ref="fake-offer", slot_ref="fake-slot")
                code, outcome = self.run_cli(json.dumps(p))
                self.assertEqual(code, 0)
                self.assertEqual(outcome["classification"],
                                 "CONSISTENT_FOR_HUMAN_REVIEW")

    def test_blank_post_decision_optional_ref_is_incomplete(self):
        p = packet()
        stage(p, "booking_commit")["slot_ref"] = ""
        code, outcome = self.run_cli(json.dumps(p))
        self.assertEqual(code, 2)
        self.assertEqual(outcome["classification"], "INCOMPLETE")
        self.assertIn("invalid_optional_post_decision_ref", outcome["issues"])

    def test_terminal_failed_offer_and_claimed_clicks_fail_closed(self):
        p = packet()
        stage(p, "offer")["delivery_status"] = "failed"
        stage(p, "offer")["private_reason"] = SECRET
        code, outcome = self.run_cli(json.dumps(p))
        self.assertEqual(code, 2)
        self.assertEqual(outcome["classification"], "INCONSISTENT")
        self.assertIn("failed_offer_with_observed_decision", outcome["issues"])

    def test_failed_offer_only_stays_incomplete_without_fabricated_steps(self):
        p = packet()
        stage(p, "offer")["delivery_status"] = "failed"
        p["events"] = p["events"][:4]
        code, outcome = self.run_cli(json.dumps(p))
        self.assertEqual(code, 2)
        self.assertEqual(outcome["classification"], "INCOMPLETE")
        self.assertNotIn("failed_offer_with_observed_decision", outcome["issues"])

    def test_malformed_json_never_echoes_private_looking_payload(self):
        code, outcome = self.run_cli('{"run_id": "' + SECRET + '", "events": [}')
        self.assertEqual(code, 2)
        self.assertEqual(outcome["issues"], ["unreadable_or_invalid_json"])


if __name__ == "__main__":
    unittest.main()
