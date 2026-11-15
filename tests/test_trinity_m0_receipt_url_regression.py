"""Synthetic offline regression cases only; no providers, network or patient data."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
import importlib.util
import unittest

module_file = Path(__file__).resolve().parents[1] / "tools/trinity_m0_receipt_sanity.py"
spec = importlib.util.spec_from_file_location("trinity_check", module_file)
check = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check)


def fixture():
    origin = datetime(2026, 11, 15, 12, 0, tzinfo=timezone.utc)
    events = []
    for i, stage in enumerate(check.STAGES):
        event = {
            "stage": stage,
            "run_id": "synthetic-v5",
            "source_sha": "a" * 40,
            "outcome": "observed",
            "occurred_at_utc": (origin + timedelta(seconds=15 * i)).isoformat(),
            "receipt_url": "https://github.com/example/nexus/issues/46#issuecomment-1",
        }
        if stage in check.DECISION_STAGES:
            event.update(offer_ref="offer", slot_ref="slot")
        if stage == "offer":
            event.update(
                ttl_seconds=300,
                expires_at_utc=(origin + timedelta(seconds=45 + 300)).isoformat(),
            )
        events.append(event)
    return {
        "run_id": "synthetic-v5",
        "source_sha": "a" * 40,
        "environment": "TEST",
        "events": events,
    }


class ReceiptURLTest(unittest.TestCase):
    def test_complete_synthetic_fixture_remains_review_only(self):
        result = check.inspect(fixture())
        self.assertEqual(result["classification"], "CONSISTENT_FOR_HUMAN_REVIEW")
        self.assertFalse(result["m0_homologated"])

    def test_url_without_hostname_does_not_count_as_evidence_link(self):
        packet = fixture()
        packet["events"][8]["receipt_url"] = "https://"
        result = check.inspect(packet)
        self.assertEqual(result["classification"], "INCOMPLETE")
        self.assertIn("missing_sanitized_evidence_link", result["issues"])
        self.assertFalse(result["m0_homologated"])

    def test_url_with_query_but_without_hostname_is_incomplete(self):
        packet = fixture()
        packet["events"][0]["receipt_url"] = "https://?token=DO_NOT_ECHO"
        result = check.inspect(packet)
        self.assertEqual(result["classification"], "INCOMPLETE")
        self.assertNotIn("DO_NOT_ECHO", str(result))

    def test_url_with_embedded_credentials_is_not_accepted(self):
        packet = fixture()
        packet["events"][2]["receipt_url"] = "https://secret:password@example.com/item"
        result = check.inspect(packet)
        self.assertEqual(result["classification"], "INCOMPLETE")
        self.assertNotIn("password", str(result))

    def test_malformed_bracketed_authority_is_incomplete_not_exception(self):
        packet = fixture()
        packet["events"][2]["receipt_url"] = "https://[broken/receipt"
        result = check.inspect(packet)
        self.assertEqual(result["classification"], "INCOMPLETE")
        self.assertIn("missing_sanitized_evidence_link", result["issues"])

    def test_valid_https_url_with_fragment_remains_compatible(self):
        packet = fixture()
        packet["events"][9]["receipt_url"] = "https://github.com/example/nexus/issues/46#issuecomment-1"
        self.assertEqual(check.inspect(packet)["classification"], "CONSISTENT_FOR_HUMAN_REVIEW")


    def test_non_numeric_port_does_not_count_as_receipt(self):
        packet = fixture()
        packet["events"][3]["receipt_url"] = "https://evidence.example:notaport/path"
        result = check.inspect(packet)
        self.assertEqual(result["classification"], "INCOMPLETE")
        self.assertIn("missing_sanitized_evidence_link", result["issues"])
        self.assertFalse(result["m0_homologated"])

    def test_out_of_range_port_does_not_count_as_receipt(self):
        packet = fixture()
        packet["events"][3]["receipt_url"] = "https://evidence.example:99999/path"
        result = check.inspect(packet)
        self.assertEqual(result["classification"], "INCOMPLETE")
        self.assertIn("missing_sanitized_evidence_link", result["issues"])

    def test_zero_port_does_not_count_as_receipt(self):
        packet = fixture()
        packet["events"][3]["receipt_url"] = "https://evidence.example:0/path"
        self.assertEqual(check.inspect(packet)["classification"], "INCOMPLETE")

    def test_leading_whitespace_does_not_count_as_receipt(self):
        packet = fixture()
        packet["events"][8]["receipt_url"] = " https://evidence.example/path"
        result = check.inspect(packet)
        self.assertEqual(result["classification"], "INCOMPLETE")
        self.assertIn("missing_sanitized_evidence_link", result["issues"])

    def test_trailing_whitespace_does_not_count_as_receipt(self):
        packet = fixture()
        packet["events"][8]["receipt_url"] = "https://evidence.example/path "
        self.assertEqual(check.inspect(packet)["classification"], "INCOMPLETE")

    def test_valid_explicit_https_port_remains_compatible(self):
        packet = fixture()
        packet["events"][8]["receipt_url"] = "https://evidence.example:443/path"
        result = check.inspect(packet)
        self.assertEqual(result["classification"], "CONSISTENT_FOR_HUMAN_REVIEW")
        self.assertFalse(result["m0_homologated"])


    def test_raw_space_inside_hostname_is_not_a_valid_receipt(self):
        packet = fixture()
        packet["events"][8]["receipt_url"] = "https://bad host.example/path"
        self.assertEqual(check.inspect(packet)["classification"], "INCOMPLETE")

    def test_raw_space_inside_path_is_not_a_valid_receipt(self):
        packet = fixture()
        packet["events"][8]["receipt_url"] = "https://good.example/path with space"
        self.assertEqual(check.inspect(packet)["classification"], "INCOMPLETE")

    def test_control_character_inside_path_is_not_a_valid_receipt(self):
        packet = fixture()
        packet["events"][8]["receipt_url"] = "https://good.example/path\\x00bad"
        self.assertEqual(check.inspect(packet)["classification"], "INCOMPLETE")

    def test_backslash_in_authority_is_not_a_valid_receipt(self):
        packet = fixture()
        packet["events"][8]["receipt_url"] = "https://good.example\\\\shadow/path"
        self.assertEqual(check.inspect(packet)["classification"], "INCOMPLETE")

    def test_percent_encoded_space_still_counts_as_syntax(self):
        packet = fixture()
        packet["events"][8]["receipt_url"] = "https://good.example/%20safe"
        self.assertEqual(check.inspect(packet)["classification"], "CONSISTENT_FOR_HUMAN_REVIEW")

    def test_port_443_still_counts_as_syntax(self):
        packet = fixture()
        packet["events"][8]["receipt_url"] = "https://good.example:443/valid"
        self.assertEqual(check.inspect(packet)["classification"], "CONSISTENT_FOR_HUMAN_REVIEW")


if __name__ == "__main__":
    unittest.main()
