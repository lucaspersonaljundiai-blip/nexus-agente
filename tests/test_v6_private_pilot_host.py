"""No-provider unit tests for the private host state machine."""
import unittest
from types import SimpleNamespace

from scripts.v6_private_pilot_composition import V6PrivatePilotComposition
from scripts.v6_private_pilot_host import V6PrivatePilotHost, Tick
from scripts.v6_independent_booking import Outcome


class FakeOffers:
    def __init__(self):
        self.snapshot = None
        self.receipt = None
    def current(self, ref):
        return self.snapshot
    def confirmed_for_receipt(self, ref):
        return self.receipt


class HostTests(unittest.TestCase):
    def setUp(self):
        self.pilot = object.__new__(V6PrivatePilotComposition)
        self.pilot._enabled = True
        self.pilot._menu_sender = object()
        self.pilot._run = SimpleNamespace(_binding=(
            "nia-v6-private-ci", "clinic-ci", "calendar-ci"))
        self.pilot._executor = SimpleNamespace(_offer_ref="offer-ci")
        self.offers = FakeOffers()
        self.pilot._offers = self.offers
        self.counts = {"slot":0, "confirmation":0, "booking":0, "receipt":0}
        self.outcome = Outcome.CONFIRMED
        def slot(ref):
            self.counts["slot"] += 1
            return "ACCEPTED_BY_META"
        def confirmation(ref):
            self.counts["confirmation"] += 1
            return "ACCEPTED_BY_META"
        def booking():
            self.counts["booking"] += 1
            return self.outcome
        def receipt(ref):
            self.counts["receipt"] += 1
            return "ALREADY_ATTEMPTED"
        self.pilot.send_slots_once = slot
        self.pilot.send_confirmation_once = confirmation
        self.pilot.process_confirmed_once = booking
        self.pilot.send_booking_receipt_once = receipt
        self.pilot.start_once = lambda: "STARTED"
        self.pilot.hold_once = lambda: "HELD"
        self.allowed = True
        self.host = V6PrivatePilotHost(
            self.pilot, offer_ref="offer-ci",
            current_operator_authority=lambda binding, ref:
                self.allowed and ref == "offer-ci", enabled=True)

    def test_default_disabled_denies_without_effects(self):
        h = V6PrivatePilotHost(
            self.pilot, offer_ref="offer-ci",
            current_operator_authority=lambda *args: True)
        self.assertEqual(h.start_once(), "DENIED")
        self.assertEqual(h.tick_once().step, Tick.DENIED)
        self.assertEqual(sum(self.counts.values()), 0)

    def test_no_offer_never_books(self):
        self.assertEqual(self.host.tick_once().step, Tick.NO_ACTIVE_OFFER)
        self.assertEqual(sum(self.counts.values()), 0)

    def test_first_click_prompt_only(self):
        self.offers.snapshot = SimpleNamespace(state="OFFERED")
        result = self.host.tick_once()
        self.assertEqual(result.step, Tick.SLOT_SEND_ATTEMPTED)
        self.assertEqual(self.counts, dict(slot=1, confirmation=0, booking=0, receipt=0))

    def test_second_click_prompt_only(self):
        self.offers.snapshot = SimpleNamespace(state="SELECTED")
        result = self.host.tick_once()
        self.assertEqual(result.step, Tick.CONFIRM_PROMPT_ATTEMPTED)
        self.assertEqual(self.counts, dict(slot=0, confirmation=1, booking=0, receipt=0))

    def test_confirmed_booking_generates_one_receipt_attempt(self):
        self.offers.snapshot = SimpleNamespace(state="CONFIRMED")
        result = self.host.tick_once()
        self.assertEqual(result.step, Tick.BOOKING_CONFIRMED_RECEIPT_ATTEMPTED)
        self.assertEqual(result.detail, "ALREADY_ATTEMPTED")
        self.assertEqual(self.counts, dict(slot=0, confirmation=0, booking=1, receipt=1))

    def test_unknown_calendar_result_never_notifies(self):
        self.offers.snapshot = SimpleNamespace(state="CONFIRMED")
        self.outcome = Outcome.PENDING
        result = self.host.tick_once()
        self.assertEqual(result.step, Tick.BOOKING_PENDING_NO_RETRY)
        self.assertEqual(self.counts["receipt"], 0)

    def test_expired_offer_may_notify_but_never_rebook(self):
        self.offers.receipt = SimpleNamespace(state="CONFIRMED")
        result = self.host.tick_once()
        self.assertEqual(result.step, Tick.RECEIPT_ONLY_ATTEMPTED)
        self.assertEqual(self.counts["booking"], 0)
        self.assertEqual(self.counts["receipt"], 1)

    def test_revoked_operator_cannot_start_send_or_reconcile(self):
        self.allowed = False
        self.offers.snapshot = SimpleNamespace(state="OFFERED")
        self.assertEqual(self.host.start_once(), "DENIED")
        self.assertEqual(self.host.tick_once().step, Tick.DENIED)
        self.assertEqual(self.host.hold_once(), "DENIED")
        self.assertEqual(sum(self.counts.values()), 0)

    def test_recheck_authority_before_provider_action(self):
        calls = [0]
        def revoke_on_second_check(binding, ref):
            calls[0] += 1
            return calls[0] == 1
        self.host._authority = revoke_on_second_check
        self.offers.snapshot = SimpleNamespace(state="CONFIRMED")
        self.assertEqual(self.host.tick_once().step, Tick.DENIED)
        self.assertEqual(sum(self.counts.values()), 0)

    def test_wrong_offer_binding_refused(self):
        with self.assertRaises(PermissionError):
            V6PrivatePilotHost(
                self.pilot, offer_ref="wrong-offer",
                current_operator_authority=lambda *args: True,
                enabled=True)


if __name__ == "__main__":
    unittest.main()
