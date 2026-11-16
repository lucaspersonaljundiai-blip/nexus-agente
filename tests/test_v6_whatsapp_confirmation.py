"""Pure signed Meta second-click regression, no secrets or network."""
import hashlib
import hmac
import json
import unittest
from datetime import datetime, timedelta, timezone

from scripts.v6_existing_whatsapp_choice_bridge import verify_first_click
from scripts.v6_reused_menus import V6Offer, build_v6_slot_menu
from scripts.v6_whatsapp_confirmation import (
    build_confirmation_menu, confirmation_choice_id, verify_second_click,
)
from scripts.v6_whatsapp_choice_intake import V6IntakeRejected

KEY = b"disposable-v6-key-" + b"x" * 32
SECRET = b"disposable-v6-meta-" + b"y" * 32
CLINIC = "ci-clinic"
SENDER = "5511999999999"
PHONE_ID = "123456789012345"


def make_signed(choice_id, msg_id):
    payload = {
        "object": "whatsapp_business_account",
        "entry": [{"changes": [{"field": "messages", "value": {
            "messaging_product": "whatsapp",
            "metadata": {"phone_number_id": PHONE_ID},
            "messages": [{"from": SENDER, "id": msg_id, "type": "interactive",
                          "interactive": {"type": "button_reply",
                                          "button_reply": {"id": choice_id}}}],
        }}]}],
    }
    raw = json.dumps(payload, separators=(",", ":")).encode()
    return raw, "sha256=" + hmac.new(SECRET, raw, hashlib.sha256).hexdigest()


def verify_kwargs():
    return dict(app_secret=SECRET, clinic_phone_ids={CLINIC: PHONE_ID},
                clinic_id=CLINIC, test_phone_number_id=PHONE_ID,
                allowed_sender=SENDER, digest_key=KEY, enabled=True)


class V6ConfirmationTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 11, 15, 21, tzinfo=timezone.utc)
        sender_digest = hmac.new(
            KEY, ("sender\0" + CLINIC + "\0" + SENDER).encode(),
            hashlib.sha256).hexdigest()
        self.offer = V6Offer(
            "nia-v6-test-001", CLINIC, sender_digest, "offer-001",
            self.now + timedelta(minutes=10),
            (("slot-1", "2026-11-16T09:00:00+00:00"),))
        first_id = build_v6_slot_menu(self.offer, digest_key=KEY)["choice_ids"][0]
        first_raw, first_sig = make_signed(first_id, "wamid.TEST.first.01")
        self.first = verify_first_click(
            first_raw, first_sig, offer=self.offer, now=self.now,
            **verify_kwargs())

    def second(self, choice=None, msg_id="wamid.TEST.second.02", **changes):
        choice = choice or confirmation_choice_id(
            self.offer, self.first.slot_id, self.first.event_digest,
            digest_key=KEY, now=self.now)
        raw, signature = make_signed(choice, msg_id)
        kwargs = dict(offer=self.offer, selected_slot=self.first.slot_id,
                      selection_event_digest=self.first.event_digest,
                      now=self.now, **verify_kwargs())
        kwargs.update(changes)
        return verify_second_click(raw, signature, **kwargs)

    def test_confirm_only_after_distinct_signed_second_message(self):
        menu = build_confirmation_menu(
            self.offer, self.first.slot_id, self.first.event_digest,
            digest_key=KEY, now=self.now)
        self.assertEqual(len(menu["choice_ids"]), 1)
        self.assertIn("16/11/2026 06:00", menu["body"])
        self.assertIn("horário de Brasília", menu["body"])
        self.assertIn("Ainda não foi agendado", menu["body"])
        self.assertNotIn("09:00", menu["body"])
        result = self.second(choice=menu["choice_ids"][0])
        self.assertEqual(result.selection_event_digest,
                         self.first.event_digest)
        self.assertNotEqual(result.confirmation_event_digest,
                            self.first.event_digest)
        self.assertTrue(result.requires_professional_authority)

    def test_different_persisted_slot_has_different_confirmation_time(self):
        other = V6Offer(
            self.offer.run_id, self.offer.clinic_id,
            self.offer.sender_digest, self.offer.offer_ref,
            self.offer.expires_at,
            (("slot-1", "2026-11-16T10:00:00+00:00"),))
        a = build_confirmation_menu(
            self.offer, self.first.slot_id, self.first.event_digest,
            digest_key=KEY, now=self.now)
        b = build_confirmation_menu(
            other, self.first.slot_id, self.first.event_digest,
            digest_key=KEY, now=self.now)
        self.assertIn("16/11/2026 06:00", a["body"])
        self.assertIn("16/11/2026 07:00", b["body"])
        self.assertNotEqual(a["body"], b["body"])

    def test_second_precision_is_displayed_exactly(self):
        precise = V6Offer(
            self.offer.run_id, self.offer.clinic_id,
            self.offer.sender_digest, self.offer.offer_ref,
            self.offer.expires_at,
            (("slot-1", "2026-11-16T09:00:25+00:00"),))
        menu = build_confirmation_menu(
            precise, self.first.slot_id, self.first.event_digest,
            digest_key=KEY, now=self.now)
        self.assertIn("16/11/2026 06:00:25", menu["body"])
        self.assertIn("Ainda não foi agendado", menu["body"])

    def test_naive_persisted_time_refuses_confirmation_menu(self):
        invalid = V6Offer(
            self.offer.run_id, self.offer.clinic_id,
            self.offer.sender_digest, self.offer.offer_ref,
            self.offer.expires_at,
            (("slot-1", "2026-11-16T09:00:00"),))
        with self.assertRaises(V6IntakeRejected):
            build_confirmation_menu(
                invalid, "slot-1", self.first.event_digest,
                digest_key=KEY, now=self.now)

    def test_mismatched_selection_refuses_confirmation_menu(self):
        with self.assertRaises(V6IntakeRejected):
            build_confirmation_menu(
                self.offer, "not-in-persisted-offer", self.first.event_digest,
                digest_key=KEY, now=self.now)

    def test_replayed_first_message_rejected_as_second(self):
        with self.assertRaises(V6IntakeRejected):
            self.second(msg_id="wamid.TEST.first.01")

    def test_first_click_token_rejected_as_second(self):
        first_id = build_v6_slot_menu(self.offer, digest_key=KEY)["choice_ids"][0]
        with self.assertRaises(V6IntakeRejected):
            self.second(choice=first_id)

    def test_confirmation_from_wrong_selection_rejected(self):
        with self.assertRaises(V6IntakeRejected):
            self.second(selection_event_digest="a" * 64)

    def test_expired_offer_rejected(self):
        with self.assertRaises(V6IntakeRejected):
            self.second(now=self.offer.expires_at)

    def test_disabled_by_default(self):
        with self.assertRaises(V6IntakeRejected):
            self.second(enabled=False)


if __name__ == "__main__":
    unittest.main()
