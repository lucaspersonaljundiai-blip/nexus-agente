"""Trinity-only synthetic cross-lane acceptance vectors.

This asserts interval math against hand-specified held intervals. It DOES NOT
exercise Morpheus ChangeStore, Skynet owner, a DB transaction or any provider.
Pending/unknown occupancy must be proven independently in real PG before use.
"""
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone

from trinity_owner_interval_reference import (
    BufferedInterval, intervals_conflict, validate_candidate,
)

UTC = timezone.utc


def interval(start_minute, end_minute, *, clinic="c1", doctor="p1",
             before=0, after=0):
    midnight = datetime(2026, 10, 26, tzinfo=UTC)
    return BufferedInterval(clinic, doctor,
                            midnight + timedelta(minutes=start_minute),
                            midnight + timedelta(minutes=end_minute),
                            timedelta(minutes=before), timedelta(minutes=after))


def conflicts_held(candidate, held):
    """Validate all inputs, including when held is empty; no durable claim."""
    validate_candidate(candidate)
    found_conflict = False
    for occupied in held:
        validate_candidate(occupied)
        if intervals_conflict(candidate, occupied):
            found_conflict = True
    return found_conflict


class CrossLaneContractTests(unittest.TestCase):
    def setUp(self):
        # Existing booking 10:00-10:30; a reschedule proposes 11:00-11:30.
        self.old = interval(600, 630, before=5, after=10)
        self.target = interval(660, 690, before=5, after=10)

    def test_twelve_cross_lane_acceptance_vectors(self):
        """Expected snapshots, not proof any live journal holds these rows."""
        rows = [
            ("create collides with pending change target", interval(665, 680),
             (self.old, self.target), True),
            ("create collides with pending change source", interval(610, 625),
             (self.old, self.target), True),
            ("create collides with unknown change target", interval(665, 680),
             (self.old, self.target), True),
            ("create collides with unknown change source", interval(610, 625),
             (self.old, self.target), True),
            ("create cannot claim uncertain cancel source", interval(610, 625),
             (self.old,), True),
            ("buffer-only collision with pending change", interval(640, 657),
             (self.old, self.target), True),
            ("after applied change target remains occupied", interval(675, 690),
             (self.target,), True),
            ("applied change old time may reopen after committed release", interval(610, 625),
             (self.target,), False),
            ("different professional may claim same time", interval(665, 680, doctor="p2"),
             (self.old, self.target), False),
            ("different clinic may claim same time", interval(665, 680, clinic="c2"),
             (self.old, self.target), False),
            ("exact boundary after target with no candidate buffers", interval(700, 715),
             (self.old, self.target), False),
            ("exact boundary before old expanded start", interval(580, 595),
             (self.old, self.target), False),
        ]
        self.assertEqual(len(rows), 12)
        for name, candidate, held, expected in rows:
            with self.subTest(case=name):
                self.assertIs(conflicts_held(candidate, held), expected)

    def test_asymmetric_buffers_do_not_require_equal_settings(self):
        original = interval(600, 630, before=0, after=20)
        colliding = interval(649, 660, before=0, after=0)
        boundary = interval(650, 660, before=0, after=0)
        self.assertTrue(intervals_conflict(original, colliding))
        self.assertTrue(intervals_conflict(colliding, original))
        self.assertFalse(intervals_conflict(original, boundary))

    def test_old_and_target_are_distinct_holds_until_final_authoritative_commit(self):
        # Fixtures intentionally retain both occupancy projections for pending,
        # unknown and lost-ACK. There is no simulated expiry-based release.
        for state in ("pending", "unknown", "lost_commit_ack"):
            with self.subTest(state=state):
                held = (self.old, self.target)
                self.assertTrue(conflicts_held(interval(610, 620), held))
                self.assertTrue(conflicts_held(interval(670, 680), held))

    def test_resource_scope_ignores_unit_calendar_labels(self):
        # Unit/calendar deliberately are not keys in BufferedInterval.
        self.assertEqual(set(BufferedInterval.__dataclass_fields__),
                         {"clinic_id", "professional_id", "begins_at", "ends_at",
                          "buffer_before", "buffer_after"})
        self.assertTrue(intervals_conflict(self.target, replace(self.target)))

    def test_reject_malformed_cross_lane_candidate_even_when_no_held_rows(self):
        # The first booking has no held rows; validation must still run.
        invalid = [
            ("identity", replace(self.old, clinic_id="invalid identity"), "identity"),
            ("naive time", replace(self.old, begins_at=self.old.begins_at.replace(tzinfo=None)),
             "timezone"),
            ("zero duration", replace(self.old, ends_at=self.old.begins_at),
             "positive duration"),
            ("reverse duration", replace(self.old, ends_at=self.old.begins_at - timedelta(seconds=1)),
             "positive duration"),
            ("negative buffer", replace(self.old, buffer_before=timedelta(minutes=-1)),
             "buffers must"),
        ]
        for name, candidate, diagnostic in invalid:
            with self.subTest(case=name):
                with self.assertRaisesRegex(ValueError, diagnostic):
                    conflicts_held(candidate, ())
        self.assertFalse(conflicts_held(self.old, ()))

    def test_corrupt_held_row_rejected_even_after_known_collision(self):
        corrupt = replace(self.target, buffer_after=timedelta(minutes=-1))
        # A short-circuiting any() must not hide malformed occupancy rows.
        with self.assertRaisesRegex(ValueError, "buffers must"):
            conflicts_held(self.old, (self.old, corrupt))


if __name__ == "__main__":
    unittest.main()
