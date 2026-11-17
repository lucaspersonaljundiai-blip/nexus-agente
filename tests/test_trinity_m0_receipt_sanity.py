"""Only synthetic evidence; no provider, database, Render, or patient data."""

from datetime import datetime, timedelta, timezone
import importlib.util
from pathlib import Path
import unittest

MODULE = Path(__file__).resolve().parents[1] / "tools" / "trinity_m0_receipt_sanity.py"
spec = importlib.util.spec_from_file_location("trinity_m0_receipt_sanity", MODULE)
checker = importlib.util.module_from_spec(spec)
spec.loader.exec_module(checker)
SHA = "b" * 40
RUN = "test-run-20261115-v4"
START = datetime(2026, 11, 15, 2, 56, tzinfo=timezone.utc)


def iso(m):
    return (START + timedelta(minutes=m)).isoformat()


def fixture():
    events = []
    for i, stage in enumerate(checker.STAGES):
        ev = {
            "stage": stage,
            "run_id": RUN,
            "source_sha": SHA,
            "outcome": "observed",
            "occurred_at_utc": iso(i * 0.25),
            "receipt_url": "https://github.com/example/test/issues/1#issuecomment-1",
        }
        if stage in checker.DECISION_STAGES:
            ev.update(offer_ref="synthetic-offer", slot_ref="synthetic-slot")
        if stage == "offer":
            ev.update(ttl_seconds=300, expires_at_utc=iso(5.75))
        events.append(ev)
    return {"run_id": RUN, "source_sha": SHA, "environment": "TEST", "events": events}


class ReceiptSanityTest(unittest.TestCase):
    def test_complete_packet_is_only_consistent_not_homologated(self):
        result = checker.inspect(fixture())
        self.assertEqual(result["classification"], "CONSISTENT_FOR_HUMAN_REVIEW")
        self.assertFalse(result["m0_homologated"])

    def test_missing_calendar_event_is_incomplete(self):
        packet = fixture()
        packet["events"] = [x for x in packet["events"] if x["stage"] != "calendar_event_visible"]
        result = checker.inspect(packet)
        self.assertEqual(result["classification"], "INCOMPLETE")
        self.assertIn("calendar_event_visible", result["missing_stages"])

    def test_cross_run_contamination_is_inconsistent(self):
        packet = fixture()
        packet["events"][0]["run_id"] = "another-run"
        result = checker.inspect(packet)
        self.assertIn("cross_run_or_source_evidence", result["issues"])
        self.assertEqual(result["classification"], "INCONSISTENT")

    def test_slot_substitution_is_inconsistent(self):
        packet = fixture()
        packet["events"][5]["slot_ref"] = "different-slot"
        result = checker.inspect(packet)
        self.assertIn("offer_or_slot_changed_between_decisions", result["issues"])

    def test_missing_confirmation_never_counts_as_two_decisions(self):
        packet = fixture()
        packet["events"] = [x for x in packet["events"] if x["stage"] != "confirmation"]
        result = checker.inspect(packet)
        self.assertEqual(result["classification"], "INCOMPLETE")

    def test_confirmation_at_expiry_is_inconsistent(self):
        packet = fixture()
        packet["events"][5]["occurred_at_utc"] = iso(5.75)
        result = checker.inspect(packet)
        self.assertIn("confirmation_at_or_after_expiry", result["issues"])

    def test_commit_at_expiry_is_inconsistent_even_with_early_confirmation(self):
        packet = fixture()
        # Keep the rest of the reported sequence chronological to isolate TTL.
        for index, minute in ((7, 5.75), (8, 5.80), (9, 5.85)):
            packet["events"][index]["occurred_at_utc"] = iso(minute)
        result = checker.inspect(packet)
        self.assertEqual(result["classification"], "INCONSISTENT")
        self.assertIn("booking_commit_at_or_after_expiry", result["issues"])
        self.assertNotIn("nonmonotonic_m0_stage_sequence", result["issues"])
        self.assertFalse(result["m0_homologated"])

    def test_late_commit_across_utc_and_brt_is_inconsistent(self):
        packet = fixture()
        for index, minute in ((7, 5.76), (8, 5.80), (9, 5.85)):
            packet["events"][index]["occurred_at_utc"] = iso(minute)
        packet["events"][7]["occurred_at_utc"] = datetime.fromisoformat(
            packet["events"][7]["occurred_at_utc"]
        ).astimezone(timezone(timedelta(hours=-3))).isoformat()
        result = checker.inspect(packet)
        self.assertEqual(result["classification"], "INCONSISTENT")
        self.assertIn("booking_commit_at_or_after_expiry", result["issues"])
        self.assertNotIn("nonmonotonic_m0_stage_sequence", result["issues"])

    def test_exact_300_seconds_across_timezones_is_consistent(self):
        packet = fixture()
        offer = packet["events"][3]
        offer["expires_at_utc"] = datetime.fromisoformat(
            offer["expires_at_utc"]
        ).astimezone(timezone(timedelta(hours=-3))).isoformat()
        self.assertEqual(
            checker.inspect(packet)["classification"], "CONSISTENT_FOR_HUMAN_REVIEW"
        )

    def test_declared_300_but_actual_105_seconds_is_inconsistent(self):
        packet = fixture()
        packet["events"][3]["expires_at_utc"] = iso(2.5)
        result = checker.inspect(packet)
        self.assertEqual(result["classification"], "INCONSISTENT")
        self.assertIn("offer_expiry_mismatch_300s", result["issues"])

    def test_declared_300_but_actual_301_seconds_is_inconsistent(self):
        packet = fixture()
        offer = packet["events"][3]
        offer["expires_at_utc"] = (
            datetime.fromisoformat(offer["occurred_at_utc"])
            + timedelta(seconds=301)
        ).isoformat()
        result = checker.inspect(packet)
        self.assertEqual(result["classification"], "INCONSISTENT")
        self.assertIn("offer_expiry_mismatch_300s", result["issues"])

    def test_commit_before_revalidation_is_inconsistent(self):
        packet = fixture()
        packet["events"][7]["occurred_at_utc"] = iso(1.40)
        result = checker.inspect(packet)
        self.assertEqual(result["classification"], "INCONSISTENT")
        self.assertIn("nonmonotonic_m0_stage_sequence", result["issues"])
        self.assertFalse(result["m0_homologated"])

    def test_inbound_after_other_events_is_inconsistent(self):
        packet = fixture()
        packet["events"][0]["occurred_at_utc"] = iso(3.0)
        result = checker.inspect(packet)
        self.assertIn("nonmonotonic_m0_stage_sequence", result["issues"])

    def test_patient_confirmation_before_calendar_visibility_is_inconsistent(self):
        packet = fixture()
        packet["events"][9]["occurred_at_utc"] = iso(1.85)
        result = checker.inspect(packet)
        self.assertIn("nonmonotonic_m0_stage_sequence", result["issues"])

    def test_causal_order_across_timezones_is_consistent(self):
        packet = fixture()
        packet["events"][7]["occurred_at_utc"] = datetime.fromisoformat(
            packet["events"][7]["occurred_at_utc"]
        ).astimezone(timezone(timedelta(hours=-3))).isoformat()
        result = checker.inspect(packet)
        self.assertEqual(result["classification"], "CONSISTENT_FOR_HUMAN_REVIEW")
        self.assertFalse(result["m0_homologated"])

    def test_explicit_cross_environment_evidence_is_inconsistent(self):
        packet = fixture()
        packet["events"][2]["environment"] = "PROD"
        result = checker.inspect(packet)
        self.assertEqual(result["classification"], "INCONSISTENT")
        self.assertIn("cross_environment_evidence", result["issues"])
        self.assertFalse(result["m0_homologated"])

    def test_optional_matching_environment_is_compatible(self):
        packet = fixture()
        packet["events"][2]["environment"] = "TEST"
        self.assertEqual(
            checker.inspect(packet)["classification"], "CONSISTENT_FOR_HUMAN_REVIEW"
        )

    def test_source_mismatch_is_inconsistent(self):
        packet = fixture()
        packet["events"][8]["source_sha"] = "a" * 40
        self.assertEqual(checker.inspect(packet)["classification"], "INCONSISTENT")

    def test_unknown_fields_never_leak_to_output(self):
        packet = fixture()
        packet["events"][0]["patient_phone"] = "SECRET_PHONE_NOT_PRINT"
        packet["access_token"] = "SECRET_TOKEN_NOT_PRINT"
        result = str(checker.inspect(packet))
        self.assertNotIn("SECRET_", result)

    def test_no_extra_g07_doctor_message_or_g08_required(self):
        packet = fixture()
        self.assertEqual(checker.inspect(packet)["classification"], "CONSISTENT_FOR_HUMAN_REVIEW")


    def test_optional_matching_operation_ref_is_consistent(self):
        packet = fixture()
        for event in packet["events"]:
            event["operation_ref"] = "opaque-example-op"
        result = checker.inspect(packet)
        self.assertEqual(result["classification"], "CONSISTENT_FOR_HUMAN_REVIEW")
        self.assertFalse(result["m0_homologated"])

    def test_explicit_cross_operation_is_inconsistent_without_value_echo(self):
        packet = fixture()
        packet["events"][7]["operation_ref"] = "SECRET_DIFFERENT_OPERATION"
        packet["events"][8]["operation_ref"] = "SECRET_OTHER_OPERATION"
        result = checker.inspect(packet)
        self.assertEqual(result["classification"], "INCONSISTENT")
        self.assertIn("cross_operation_evidence", result["issues"])
        self.assertNotIn("SECRET_", str(result))

    def test_partial_optional_operation_ref_preserves_legacy_packets(self):
        packet = fixture()
        packet["events"][7]["operation_ref"] = "opaque-example-op"
        result = checker.inspect(packet)
        self.assertEqual(result["classification"], "CONSISTENT_FOR_HUMAN_REVIEW")
        self.assertFalse(result["m0_homologated"])

    def test_invalid_optional_operation_ref_is_incomplete(self):
        packet = fixture()
        packet["events"][0]["operation_ref"] = "  "
        result = checker.inspect(packet)
        self.assertEqual(result["classification"], "INCOMPLETE")
        self.assertIn("invalid_optional_operation_ref", result["issues"])


    def test_explicit_terminal_failed_offer_cannot_claim_signed_clicks(self):
        packet = fixture()
        packet["events"][3]["delivery_status"] = "failed"
        packet["events"][3]["provider_error_details"] = "SENSITIVE_NOT_TO_ECHO"
        result = checker.inspect(packet)
        self.assertEqual(result["classification"], "INCONSISTENT")
        self.assertIn("failed_offer_with_observed_decision", result["issues"])
        self.assertFalse(result["m0_homologated"])
        self.assertNotIn("SENSITIVE_", str(result))

    def test_failed_offer_without_clicks_is_incomplete_not_fabricated(self):
        packet = fixture()
        packet["events"][3]["delivery_status"] = "failed"
        packet["events"] = packet["events"][:4]
        result = checker.inspect(packet)
        self.assertEqual(result["classification"], "INCOMPLETE")
        self.assertIn("missing_required_stages", result["issues"])
        self.assertNotIn("failed_offer_with_observed_decision", result["issues"])

    def test_api_accepted_not_equated_with_delivery_or_homologation(self):
        packet = fixture()
        packet["events"][3]["delivery_status"] = "accepted_by_api"
        result = checker.inspect(packet)
        self.assertEqual(result["classification"], "CONSISTENT_FOR_HUMAN_REVIEW")
        self.assertFalse(result["m0_homologated"])

    def test_invalid_optional_delivery_status_is_incomplete(self):
        packet = fixture()
        packet["events"][3]["delivery_status"] = "SENSITIVE_UNVERIFIED_STATUS"
        result = checker.inspect(packet)
        self.assertEqual(result["classification"], "INCOMPLETE")
        self.assertIn("invalid_optional_offer_delivery_status", result["issues"])
        self.assertNotIn("SENSITIVE_", str(result))


class ExtremeTimestampRegressionTest(unittest.TestCase):
    def test_maximum_iso_timestamp_fails_closed_not_exception(self):
        # A legal datetime.max plus the advertised TTL overflows Python's
        # datetime. The checker should classify the packet, never crash.
        packet = fixture()
        maximum = "9999-12-31T23:59:59+00:00"
        for event in packet["events"][3:]:
            event["occurred_at_utc"] = maximum
        packet["events"][3]["expires_at_utc"] = maximum
        result = checker.inspect(packet)
        self.assertEqual(result["classification"], "INCONSISTENT")
        self.assertIn("offer_expiry_mismatch_300s", result["issues"])
        self.assertFalse(result["m0_homologated"])




class NestedJSONRegressionTest(unittest.TestCase):
    def test_json_decoder_recursion_error_fails_closed_without_path_or_value_leak(self):
        # The standard JSON decoder raises RecursionError on deeply nested
        # payloads. Use a deterministic fake decoder failure across Python
        # versions, while exercising the real CLI and output contract.
        import contextlib
        import io
        import json
        import tempfile
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "SENSITIVE_SYNTHETIC_PATH.json"
            path.write_text('{"environment":"TEST"}', encoding="utf-8")
            output = io.StringIO()
            with (patch("sys.argv", ["trinity_m0_receipt_sanity.py", str(path)]),
                  patch.object(checker.json, "load",
                               side_effect=RecursionError("SENSITIVE_SYNTHETIC_VALUE")),
                  contextlib.redirect_stdout(output)):
                code = checker.main()
            result = json.loads(output.getvalue())
            self.assertEqual(code, 2)
            self.assertEqual(result["classification"], "INCONSISTENT")
            self.assertEqual(result["issues"], ["unreadable_or_invalid_json"])
            self.assertFalse(result["m0_homologated"])
            self.assertNotIn("SENSITIVE_SYNTHETIC", output.getvalue())


    def test_integer_digit_limit_value_error_fails_closed_without_traceback(self):
        # json.load may raise ValueError (not JSONDecodeError) for a JSON
        # integer exceeding Python 3.11+'s configured digit limit.
        import contextlib
        import io
        import json
        import tempfile
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "SENSITIVE_INTEGER_PATH.json"
            path.write_text('{"number":' + '9' * 5000 + '}', encoding="utf-8")
            output, errors = io.StringIO(), io.StringIO()
            with (patch("sys.argv", ["trinity_m0_receipt_sanity.py", str(path)]),
                  patch.object(checker.json, "load",
                               side_effect=ValueError("SENSITIVE_INTEGER_VALUE")),
                  contextlib.redirect_stdout(output),
                  contextlib.redirect_stderr(errors)):
                code = checker.main()
            result = json.loads(output.getvalue())
            self.assertEqual(code, 2)
            self.assertEqual(result["classification"], "INCONSISTENT")
            self.assertEqual(result["issues"], ["unreadable_or_invalid_json"])
            self.assertFalse(result["m0_homologated"])
            self.assertEqual(errors.getvalue(), "")
            self.assertNotIn("SENSITIVE_INTEGER", output.getvalue())

    def test_actual_oversized_json_integer_fails_closed_when_limit_enabled(self):
        import contextlib
        import io
        import json
        import sys
        import tempfile
        if (not hasattr(sys, "get_int_max_str_digits")
                or sys.get_int_max_str_digits() == 0):
            self.skipTest("Python integer-string conversion limit disabled")
        digits = max(sys.get_int_max_str_digits() + 1, 5000)
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "SENSITIVE_INTEGER_PATH.json"
            path.write_text('{"number":' + '9' * digits + '}', encoding="utf-8")
            output, errors = io.StringIO(), io.StringIO()
            from unittest.mock import patch
            with (patch("sys.argv", ["trinity_m0_receipt_sanity.py", str(path)]),
                  contextlib.redirect_stdout(output),
                  contextlib.redirect_stderr(errors)):
                code = checker.main()
            result = json.loads(output.getvalue())
            self.assertEqual(code, 2)
            self.assertEqual(result["classification"], "INCONSISTENT")
            self.assertEqual(result["issues"], ["unreadable_or_invalid_json"])
            self.assertFalse(result["m0_homologated"])
            self.assertEqual(errors.getvalue(), "")
            self.assertNotIn("SENSITIVE_INTEGER", output.getvalue())


if __name__ == "__main__":
    unittest.main()
