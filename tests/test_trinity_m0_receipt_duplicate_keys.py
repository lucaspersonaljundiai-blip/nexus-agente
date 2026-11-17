"""Only synthetic, local JSON: duplicate keys must never be silently overwritten."""
import contextlib
from datetime import datetime, timedelta, timezone
import importlib.util
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

module_path = Path(__file__).resolve().parents[1] / "tools/trinity_m0_receipt_sanity.py"
spec = importlib.util.spec_from_file_location("trinity_receipt_checker_duplicates", module_path)
checker = importlib.util.module_from_spec(spec)
spec.loader.exec_module(checker)


def fixture():
    start = datetime(2026, 11, 17, tzinfo=timezone.utc)
    events = []
    for i, stage in enumerate(checker.STAGES):
        event = {
            "stage": stage, "run_id": "synthetic-run", "source_sha": "a" * 40,
            "outcome": "observed",
            "occurred_at_utc": (start + timedelta(seconds=i * 15)).isoformat(),
            "receipt_url": "https://evidence.example/fiction",
        }
        if stage in checker.DECISION_STAGES:
            event.update(offer_ref="offer-A", slot_ref="slot-A")
        if stage == "offer":
            event.update(ttl_seconds=300,
                         expires_at_utc=(start + timedelta(seconds=i * 15 + 300)).isoformat())
        events.append(event)
    return {"run_id": "synthetic-run", "source_sha": "a" * 40,
            "environment": "TEST", "events": events}


class DuplicateJsonKeysTest(unittest.TestCase):
    def classify_json(self, raw):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "sanitized.json"
            path.write_text(raw, encoding="utf-8")
            output, errors = io.StringIO(), io.StringIO()
            with (patch("sys.argv", ["trinity_m0_receipt_sanity.py", str(path)]),
                  contextlib.redirect_stdout(output),
                  contextlib.redirect_stderr(errors)):
                exit_code = checker.main()
            self.assertEqual(errors.getvalue(), "")
            result = json.loads(output.getvalue())
            self.assertFalse(result["m0_homologated"])
            return exit_code, result, output.getvalue()

    def test_nonduplicate_packet_remains_available_for_human_review(self):
        code, result, _ = self.classify_json(json.dumps(fixture()))
        self.assertEqual(code, 0)
        self.assertEqual(result["classification"], "CONSISTENT_FOR_HUMAN_REVIEW")

    def assert_rejected(self, raw):
        code, result, output = self.classify_json(raw)
        self.assertEqual(code, 2)
        self.assertEqual(result["classification"], "INCONSISTENT")
        self.assertEqual(result["issues"], ["unreadable_or_invalid_json"])
        self.assertNotIn("SECRET_NOT_FOR_OUTPUT", output)

    def test_duplicate_top_level_run_id_fails_closed(self):
        raw = json.dumps(fixture())
        self.assert_rejected(raw.replace('"run_id": "synthetic-run"',
            '"run_id": "synthetic-run", "run_id": "SECRET_NOT_FOR_OUTPUT"', 1))

    def test_escaped_duplicate_member_name_fails_closed(self):
        raw = json.dumps(fixture())
        # JSON parses an escaped character before checking duplicate names.
        self.assert_rejected(raw.replace('"run_id": "synthetic-run"',
            '"run_id": "synthetic-run", "run\\u005fid": "SECRET_NOT_FOR_OUTPUT"', 1))

    def test_duplicate_event_receipt_url_fails_closed(self):
        raw = json.dumps(fixture())
        self.assert_rejected(raw.replace('"receipt_url": "https://evidence.example/fiction"',
            '"receipt_url": "https://evidence.example/fiction", '
            '"receipt_url": "SECRET_NOT_FOR_OUTPUT"', 1))

    def test_nested_duplicate_member_fails_closed(self):
        raw = json.dumps(fixture())
        self.assert_rejected(raw[:-1] + ', "extra": {"key": 1, "key": 2}}')


    def test_non_json_nan_and_infinity_are_rejected_even_in_ignored_fields(self):
        # Python's default json.load accepts these invalid JSON constants,
        # potentially classifying a malformed evidence packet as consistent.
        base = json.dumps(fixture())
        for constant in ("NaN", "Infinity", "-Infinity"):
            with self.subTest(constant=constant, location="root"):
                self.assert_rejected(base[:-1] + ', "extra": ' + constant + '}')
            with self.subTest(constant=constant, location="nested"):
                self.assert_rejected(
                    base[:-1] + ', "extra": {"nested": ' + constant + '}}'
                )


if __name__ == "__main__":
    unittest.main()
