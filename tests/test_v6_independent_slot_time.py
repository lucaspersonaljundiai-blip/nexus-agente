"""Pure security regression for V6 selected time → Google intent binding.

No database, OAuth, Meta, credentials, or network calls.
"""
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone

from scripts.v6_private_confirmed_executor import V6ConfirmedPrivateExecutor
from scripts.v6_pg_offer_store import StoredOffer
from scripts.v6_reused_menus import V6Offer
from nexus_integrado.nexus_adaptacao.calendar_write_candidate import WriteIntent


class V6IndependentSlotTimeBindingTests(unittest.TestCase):
    def setUp(self):
        self.start = datetime(2026, 11, 16, 9, tzinfo=timezone.utc)
        self.offer = V6Offer(
            "nia-v6-time-ci01", "ci-clinic", "a" * 64,
            "offer-time-001", self.start + timedelta(days=1),
            (("slot-1", self.start.isoformat()),))
        self.proof = StoredOffer(self.offer, "CONFIRMED", "slot-1",
                                 "b" * 64, "c" * 64)
        self.intent = WriteIntent(
            "ci-clinic", "ci-calendar@example.com", "ci-doctor", "ci-unit",
            "nia-v6-time-ci01:op1", "op1", "create",
            self.start, self.start + timedelta(minutes=30))

    def matches(self, proof=None, intent=None):
        return V6ConfirmedPrivateExecutor._selected_time_matches(
            self.proof if proof is None else proof,
            self.intent if intent is None else intent)

    def test_exact_slot_time_is_accepted(self):
        self.assertTrue(self.matches())

    def test_same_instant_different_timezone_is_accepted(self):
        brasilia = timezone(timedelta(hours=-3))
        self.assertTrue(self.matches(intent=replace(
            self.intent, start=self.start.astimezone(brasilia))))

    def test_changed_google_start_is_denied(self):
        self.assertFalse(self.matches(intent=replace(
            self.intent, start=self.start + timedelta(minutes=5))))

    def test_naive_google_start_is_denied(self):
        self.assertFalse(self.matches(intent=replace(
            self.intent, start=self.start.replace(tzinfo=None))))

    def test_display_only_non_iso_slot_is_denied(self):
        changed = replace(self.offer, options=(("slot-1", "16/11 as 06h"),))
        self.assertFalse(self.matches(proof=replace(self.proof, offer=changed)))

    def test_naive_offered_timestamp_is_denied(self):
        changed = replace(self.offer, options=(
            ("slot-1", "2026-11-16T09:00:00"),))
        self.assertFalse(self.matches(proof=replace(self.proof, offer=changed)))

    def test_selected_slot_must_exist_exactly_once(self):
        self.assertFalse(self.matches(proof=replace(
            self.proof, selected_slot="slot-unknown")))
        duplicate = replace(self.offer, options=(
            ("slot-1", self.start.isoformat()),
            ("slot-1", self.start.isoformat())))
        self.assertFalse(self.matches(proof=replace(self.proof, offer=duplicate)))


if __name__ == "__main__":
    unittest.main()
