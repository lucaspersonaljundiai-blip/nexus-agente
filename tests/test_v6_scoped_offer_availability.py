"""Pure scoped availability tests; never infer appointment slots from Google."""
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone

from scripts.v6_scoped_offer_availability import V6ScopedOfferApproval
from scripts.v6_reused_menus import V6Offer
from nexus_integrado.nexus_adaptacao.rules import Slot, Appointment
from nexus_integrado.nexus_adaptacao.google_readonly import GoogleBusySnapshot


class V6ScopedOfferApprovalTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 11, 16, 14, tzinfo=timezone.utc)
        self.start = self.now + timedelta(hours=3)
        self.end = self.start + timedelta(minutes=30)
        self.slot = Slot(
            "slot-ci-1", "dentistry-ci", "doctor-ci", "unit-ci",
            self.start, self.end, source_version="approved-v1")
        self.busy = GoogleBusySnapshot(
            "v6-ci@example.com", "doctor-ci", "unit-ci",
            self.now, self.end + timedelta(hours=1),
            self.now, (), "synthetic-fingerprint")
        self.offer = V6Offer(
            "nia-v6-ci-run", "clinic-ci", "a"*64, "ci-offer",
            self.now + timedelta(minutes=5),
            (("slot-ci-1", self.start.isoformat()),))
        self.approved = [True]

    def guard(self, *, slots=None, busy=None):
        return V6ScopedOfferApproval(
            "nia-v6-ci-run", "clinic-ci",
            "v6-ci@example.com", "doctor-ci", "unit-ci",
            (self.slot,) if slots is None else slots,
            self.busy if busy is None else busy,
            lambda: self.now,
            lambda offer, slot: self.approved[0])

    def test_one_configured_slot_with_fresh_no_blockers_can_be_offered(self):
        self.assertTrue(self.guard()(self.offer))

    def test_empty_busy_calendar_alone_does_not_create_slots(self):
        self.assertFalse(self.guard(slots=())(self.offer))

    def test_unknown_slot_or_changed_time_refused(self):
        self.assertFalse(self.guard()(replace(
            self.offer, options=(("unknown", self.start.isoformat()),))))
        self.assertFalse(self.guard()(replace(
            self.offer, options=((
                "slot-ci-1", (self.start+timedelta(minutes=15)).isoformat()),
            ))))

    def test_booked_google_interval_blocks_offer(self):
        blocker = Appointment(
            "booking-ci", "synthetic-patient", "doctor-ci", "unit-ci",
            self.start+timedelta(minutes=10),
            self.end+timedelta(minutes=20))
        self.assertFalse(self.guard(busy=replace(
            self.busy, blockers=(blocker,)))(self.offer))

    def test_busy_buffer_blocks_nearby_slot(self):
        blocker = Appointment(
            "booking-ci", "synthetic-patient", "doctor-ci", "unit-ci",
            self.end, self.end+timedelta(minutes=30),
            buffer_before_minutes=5)
        self.assertFalse(self.guard(busy=replace(
            self.busy, blockers=(blocker,)))(self.offer))

    def test_old_or_incomplete_busy_snapshot_denied(self):
        self.assertFalse(self.guard(busy=replace(
            self.busy, fetched_at=self.now-timedelta(minutes=5)))(
                self.offer))
        self.assertFalse(self.guard(busy=replace(
            self.busy, period_start=self.start+timedelta(minutes=1)))(
                self.offer))

    def test_local_rules_revoked_and_unversioned_slot_denied(self):
        self.approved[0] = False
        self.assertFalse(self.guard()(self.offer))
        self.approved[0] = True
        self.assertFalse(self.guard(slots=(
            replace(self.slot, source_version=""),))(self.offer))

    def test_duplicated_or_empty_offer_denied(self):
        self.assertFalse(self.guard()(replace(
            self.offer, options=())))
        self.assertFalse(self.guard()(replace(
            self.offer, options=(
                ("slot-ci-1", self.start.isoformat()),
                ("slot-ci-1", self.start.isoformat())))))

    def test_wrong_professional_binding_denied(self):
        self.assertFalse(self.guard(busy=replace(
            self.busy, professional_id="different-ci"))(self.offer))


if __name__ == "__main__":
    unittest.main()
