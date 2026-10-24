"""Synthetic contract vectors: NOT PostgreSQL, Calendar or operational E2E."""
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone

from trinity_owner_interval_reference import BufferedInterval, intervals_conflict

UTC = timezone.utc
BEFORE = timedelta(minutes=5)
AFTER = timedelta(minutes=10)


def slot(h, m, end_h, end_m, **overrides):
    defaults = dict(clinic_id="clinic-A", professional_id="doctor-A",
                    begins_at=datetime(2026, 10, 26, h, m, tzinfo=UTC),
                    ends_at=datetime(2026, 10, 26, end_h, end_m, tzinfo=UTC),
                    buffer_before=BEFORE, buffer_after=AFTER)
    defaults.update(overrides)
    return BufferedInterval(**defaults)


class IntervalReferenceTests(unittest.TestCase):
    def setUp(self):
        self.original = slot(14, 0, 14, 30)

    def test_ten_specification_vectors(self):
        """6 of 10 conflict; key equality alone sees only one exact match."""
        vectors = [
            (slot(14, 0, 14, 30), True, "same slot"),
            (slot(14, 15, 14, 45), True, "partially overlaps"),
            (slot(14, 30, 15, 0), True, "touches raw boundary but buffers overlap"),
            (slot(14, 40, 15, 10), True, "buffer-only collision"),
            (slot(13, 40, 14, 0), True, "overlaps before original"),
            (slot(14, 0, 14, 20), True, "same start, different end"),
            (slot(14, 45, 15, 15), False, "exact buffered boundary"),
            (slot(13, 10, 13, 40), False, "safely before"),
            (slot(14, 15, 14, 45, professional_id="doctor-B"), False, "other professional"),
            (slot(14, 15, 14, 45, clinic_id="clinic-B"), False, "other clinic"),
        ]
        for candidate, conflict, name in vectors:
            with self.subTest(case=name):
                self.assertIs(intervals_conflict(self.original, candidate), conflict)
                self.assertIs(intervals_conflict(candidate, self.original), conflict)
        self.assertEqual(sum(1 for candidate, _, _ in vectors
                             if intervals_conflict(self.original, candidate)), 6)

    def test_other_calendar_or_unit_does_not_erase_same_doctor_conflict(self):
        # Reference does not key on calendar/unit; the same professional cannot
        # double-book in parallel without an explicitly reviewed capacity model.
        self.assertTrue(intervals_conflict(self.original, slot(14, 15, 14, 45)))

    def test_timezone_offsets_are_normalized_to_utc(self):
        brt = timezone(timedelta(hours=-3))
        same = slot(11, 0, 11, 30,
                    begins_at=datetime(2026, 10, 26, 11, 0, tzinfo=brt),
                    ends_at=datetime(2026, 10, 26, 11, 30, tzinfo=brt))
        self.assertTrue(intervals_conflict(self.original, same))

    def test_no_buffer_adjacency_does_not_conflict(self):
        original = slot(14, 0, 14, 30, buffer_before=timedelta(0),
                        buffer_after=timedelta(0))
        following = slot(14, 30, 15, 0, buffer_before=timedelta(0),
                         buffer_after=timedelta(0))
        self.assertFalse(intervals_conflict(original, following))

    def test_reject_naive_datetimes_and_mixed_zones(self):
        for bad in (replace(self.original, begins_at=datetime(2026, 10, 26, 14)),
                    replace(self.original, ends_at=datetime(2026, 10, 26, 14, 30))):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    intervals_conflict(bad, self.original)

    def test_reject_zero_and_reverse_durations(self):
        for end in (datetime(2026, 10, 26, 14, tzinfo=UTC),
                    datetime(2026, 10, 26, 13, 59, tzinfo=UTC)):
            with self.assertRaisesRegex(ValueError, "positive duration"):
                intervals_conflict(replace(self.original, ends_at=end), self.original)

    def test_reject_negative_and_unbounded_buffers(self):
        for amount in (-1, 1441):
            for field in ("buffer_before", "buffer_after"):
                with self.subTest(amount=amount, field=field):
                    with self.assertRaisesRegex(ValueError, "buffers must"):
                        intervals_conflict(replace(self.original,
                            **{field: timedelta(minutes=amount)}), self.original)

    def test_reject_non_string_resource_identity(self):
        for value in ("", "clinic A", "\n", True, 123, "x" * 129):
            with self.subTest(value=value):
                with self.assertRaisesRegex(ValueError, "identity"):
                    intervals_conflict(replace(self.original, clinic_id=value),
                                       slot(14, 15, 14, 45, professional_id="doctor-B"))

    def test_reject_invalid_types(self):
        with self.assertRaises(ValueError):
            intervals_conflict(self.original, object())
        with self.assertRaises(ValueError):
            intervals_conflict(replace(self.original, buffer_after=10), self.original)
        with self.assertRaises(ValueError):
            intervals_conflict(replace(self.original, begins_at="2026-10-26T14:00Z"),
                               self.original)

    def test_reject_overflowed_expansion(self):
        upper = replace(self.original,
                        begins_at=datetime(9999, 12, 31, 22, tzinfo=UTC),
                        ends_at=datetime(9999, 12, 31, 23, 59, tzinfo=UTC))
        with self.assertRaisesRegex(ValueError, "expanded interval"):
            intervals_conflict(upper, self.original)

    def test_pure_reference_does_not_hold_or_commit_booking(self):
        # The immutable input has no claim/finalize/permission/transport API.
        self.assertFalse(any(hasattr(self.original, name) for name in
                             ("claim", "finalize", "authorize", "write_event")))


if __name__ == "__main__":
    unittest.main()
