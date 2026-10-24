"""Discrete mathematical cross-check; no SQL, concurrency or provider proof."""
import unittest
from datetime import datetime, timedelta, timezone
from itertools import product

from trinity_owner_interval_reference import BufferedInterval, intervals_conflict

EPOCH = datetime(2026, 10, 24, 12, tzinfo=timezone.utc)


def candidate(start, duration, before, after, zone=timezone.utc):
    return BufferedInterval('clinic', 'doctor',
        (EPOCH + timedelta(minutes=start)).astimezone(zone),
        (EPOCH + timedelta(minutes=start + duration)).astimezone(zone),
        timedelta(minutes=before), timedelta(minutes=after))


class IndependentIntervalGrid(unittest.TestCase):
    def test_minute_cell_intersection_matches_reference(self):
        # Independent representation: discrete occupied cells, no interval
        # overlap inequality. Exact only for this integer-minute grid.
        rows = list(product(range(-2, 3), (1, 2), (0, 1), (0, 2)))
        checked = 0
        for a, b in product(rows, repeat=2):
            left = set(range(a[0] - a[2], a[0] + a[1] + a[3]))
            right = set(range(b[0] - b[2], b[0] + b[1] + b[3]))
            with self.subTest(left=a, right=b):
                self.assertIs(intervals_conflict(candidate(*a), candidate(*b)),
                              bool(left.intersection(right)))
            checked += 1
        self.assertEqual(checked, 1600)

    def test_same_instants_in_different_offsets_preserve_grid_results(self):
        zones = [timezone(timedelta(hours=h)) for h in (-12, -3, 0, 5.5, 14)]
        for zone_a, zone_b, start in product(zones, zones, range(-3, 5)):
            expected = bool(set(range(-1, 3)) & set(range(start, start + 1)))
            with self.subTest(zone_a=zone_a, zone_b=zone_b, start=start):
                self.assertIs(intervals_conflict(candidate(0, 2, 1, 1, zone_a),
                    candidate(start, 1, 0, 0, zone_b)), expected)

    def test_microsecond_at_half_open_boundary(self):
        left = candidate(0, 1, 0, 1)
        boundary = EPOCH + timedelta(minutes=2)
        for delta, expected in [(-1, True), (0, False), (1, False)]:
            right = BufferedInterval('clinic', 'doctor',
                boundary + timedelta(microseconds=delta), boundary + timedelta(minutes=1))
            with self.subTest(delta=delta):
                self.assertIs(intervals_conflict(left, right), expected)


if __name__ == '__main__':
    unittest.main()
