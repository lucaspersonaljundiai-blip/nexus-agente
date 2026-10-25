"""Pure Python tests; SQL guard below is textual, NOT a PostgreSQL test."""
from dataclasses import FrozenInstanceError, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
import unittest
from zoneinfo import ZoneInfo

from morpheus_change_evidence import ChangeEvidenceV2, OccupancyEvidenceV2


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        self.start = datetime(2026, 10, 26, 10, tzinfo=timezone.utc)
        self.source = OccupancyEvidenceV2(
            self.start, self.start + timedelta(minutes=30), "service-test",
            300, 600, "policy-v1", "a" * 64, "b" * 64)
        self.target = replace(self.source, starts=self.start + timedelta(hours=2),
                              ends=self.start + timedelta(hours=3), occupancy_digest="c" * 64)
        self.change = ChangeEvidenceV2("reschedule", 0, self.source, self.target,
                                       "confirmation-test", "d" * 64, "e" * 64)

    def test_exact_operation_mapping(self):
        result = self.change.operation_columns()
        expected = {
            "occupancy_version": 2, "operation": "reschedule",
            "starts": self.target.starts, "ends": self.target.ends,
            "source_booking_revision": 0, "source_starts": self.source.starts,
            "source_ends": self.source.ends, "source_service_id": "service-test",
            "source_buffer_before_seconds": 300, "source_buffer_after_seconds": 600,
            "source_buffer_policy_revision": "policy-v1",
            "source_buffer_policy_digest": "a" * 64, "source_occupancy_digest": "b" * 64,
            "target_service_id": "service-test", "target_buffer_before_seconds": 300,
            "target_buffer_after_seconds": 600, "target_buffer_policy_revision": "policy-v1",
            "target_buffer_policy_digest": "a" * 64, "target_occupancy_digest": "c" * 64,
            "confirmation_reference": "confirmation-test", "confirmation_digest": "d" * 64,
            "occupancy_fingerprint": "e" * 64,
        }
        self.assertEqual(result, expected)

    def test_cancel_preserves_source_and_nulls_all_target_fields(self):
        result = replace(self.change, operation="cancel", target=None).operation_columns()
        self.assertEqual((result["starts"], result["ends"]), (self.source.starts, self.source.ends))
        target = {k: v for k, v in result.items() if k.startswith("target_")}
        self.assertEqual(len(target), 6)
        self.assertTrue(all(v is None for v in target.values()))

    def test_target_and_source_required_for_operation(self):
        for edits in ({"target": None}, {"target": {}}, {"source": None},
                      {"operation": "cancel"}, {"operation": "create"}):
            with self.subTest(edits=edits), self.assertRaises(ValueError):
                replace(self.change, **edits)

    def test_positive_interval_and_inclusive_day_limit(self):
        for delta in (timedelta(0), timedelta(microseconds=-1),
                      timedelta(days=1, microseconds=1)):
            with self.subTest(delta=delta), self.assertRaises(ValueError):
                replace(self.source, ends=self.start + delta)
        for delta in (timedelta(microseconds=1), timedelta(days=1)):
            replace(self.source, ends=self.start + delta)

    def test_offsets_normalize_without_losing_microseconds(self):
        tz = timezone(timedelta(hours=-3))
        value = self.start.replace(microsecond=123456)
        result = replace(self.source, starts=value.astimezone(tz))
        self.assertEqual(result.starts, value)
        self.assertIs(result.starts.tzinfo, timezone.utc)

    def test_dst_fold_uses_elapsed_utc_time(self):
        tz = ZoneInfo("America/New_York")
        first = datetime(2026, 11, 1, 1, 30, tzinfo=tz, fold=0)
        second = first.replace(fold=1)
        result = replace(self.source, starts=first, ends=second)
        self.assertEqual(result.ends - result.starts, timedelta(hours=1))
        with self.assertRaises(ValueError):
            replace(self.source, starts=second, ends=first)

    def test_naive_and_non_datetime_rejected(self):
        for value in (self.start.replace(tzinfo=None), "2026-10-26T10:00:00Z", None):
            with self.subTest(value=value), self.assertRaises(ValueError):
                replace(self.source, starts=value)

    def test_buffer_types_bounds_and_overflow(self):
        for value in (True, None, 1.0, -1, 86401):
            for field in ("buffer_before_seconds", "buffer_after_seconds"):
                with self.subTest(value=value, field=field), self.assertRaises(ValueError):
                    replace(self.source, **{field: value})
        replace(self.source, buffer_before_seconds=0, buffer_after_seconds=86400)
        with self.assertRaises(ValueError):
            replace(self.source, starts=datetime.min.replace(tzinfo=timezone.utc),
                    ends=datetime.min.replace(tzinfo=timezone.utc) + timedelta(minutes=30))

    def test_revision_exact_integer_and_result_headroom(self):
        for value in (True, None, 0.0, -1, 9223372036854775807):
            with self.subTest(value=value), self.assertRaises(ValueError):
                replace(self.change, source_booking_revision=value)
        replace(self.change, source_booking_revision=9223372036854775806)

    def test_labels_and_digests_fail_closed_without_echoing_input(self):
        for value in ("", "label with spaces", "secret\n", "á", "x" * 251, None):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "^Invalid evidence label$"):
                replace(self.source, service_id=value)
        for value in ("A" * 64, "f" * 63, "f" * 64 + "\n", None):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "^Invalid evidence digest$"):
                replace(self.change, confirmation_digest=value)

    def test_fresh_mapping_and_frozen_value(self):
        result = self.change.operation_columns()
        result["source_service_id"] = "altered"
        self.assertEqual(self.change.operation_columns()["source_service_id"], "service-test")
        with self.assertRaises(FrozenInstanceError):
            self.source.service_id = "altered"

    def test_fabricated_coherent_values_are_shape_only(self):
        # Synthetic opaque hashes pass deliberately. This function grants no
        # authorization/durability and MUST NOT substitute trusted row readback.
        self.assertEqual(self.change.operation_columns()["occupancy_fingerprint"], "e" * 64)
        self.assertFalse(hasattr(self.change, "may_notify"))
        self.assertFalse(hasattr(self.change, "durable"))

    def test_sql_spec_explicit_positive_reschedule_guard_text_only(self):
        sql = (Path(__file__).resolve().parents[1] / "sql" /
               "morpheus_changes_occupancy_v2.sql").read_text()
        target_arm = sql.split("(operation='reschedule'", 1)[1].split(")), FALSE));", 1)[0]
        self.assertIn("ends>starts", target_arm)
        self.assertIn("ends-starts<=INTERVAL '24 hours'", target_arm)


if __name__ == "__main__":
    unittest.main()
