import hashlib
import hmac
import json
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone

from scripts.v6_existing_whatsapp_choice_bridge import (
    V6SelectedSlot, verify_first_click,
)
from scripts.v6_reused_menus import V6Offer, build_v6_slot_menu
from scripts.v6_whatsapp_choice_intake import V6IntakeRejected


APP_SECRET = b"fake-test-meta-app-secret-" + b"x" * 32
DIGEST_KEY = b"fake-test-digest-key-" + b"y" * 32
CLINIC = "ci-clinic"
PHONE_ID = "123456789012345"
SENDER = "5511999999999"


def sender_digest(sender=SENDER):
    payload = ("sender\0" + CLINIC + "\0" + sender).encode()
    return hmac.new(DIGEST_KEY, payload, hashlib.sha256).hexdigest()


class ExistingMetaChoiceBridgeTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 11, 15, 21, tzinfo=timezone.utc)
        self.offer = V6Offer(
            "nia-v6-test-001", CLINIC, sender_digest(), "offer-001",
            self.now + timedelta(minutes=5),
            (("slot-1", "2026-11-16T09:00:00+00:00"),
             ("slot-2", "2026-11-16T10:00:00+00:00")),
        )
        self.choice = build_v6_slot_menu(
            self.offer, digest_key=DIGEST_KEY)["choice_ids"][0]

    def signed(self, choice=None, sender=SENDER, message_id="wamid.TESTv6.001"):
        value = {
            "messaging_product": "whatsapp",
            "metadata": {"phone_number_id": PHONE_ID},
            "messages": [{
                "id": message_id, "from": sender, "type": "interactive",
                "interactive": {"type": "button_reply",
                                "button_reply": {"id": choice or self.choice}},
            }],
        }
        payload = {"object": "whatsapp_business_account",
                   "entry": [{"changes": [{"field": "messages",
                                            "value": value}]}]}
        raw = json.dumps(payload, separators=(",", ":")).encode()
        signature = "sha256=" + hmac.new(APP_SECRET, raw, hashlib.sha256).hexdigest()
        return raw, signature

    def evaluate(self, offer=None, raw=None, signature=None, **extra):
        if raw is None:
            raw, signature = self.signed()
        args = dict(offer=self.offer if offer is None else offer,
                    now=self.now, app_secret=APP_SECRET,
                    clinic_phone_ids={CLINIC: PHONE_ID},
                    clinic_id=CLINIC, test_phone_number_id=PHONE_ID,
                    allowed_sender=SENDER, digest_key=DIGEST_KEY,
                    enabled=True)
        args.update(extra)
        return verify_first_click(raw, signature, **args)

    def test_existing_menu_and_signed_click_match_only_first_stage(self):
        result = self.evaluate()
        self.assertIsInstance(result, V6SelectedSlot)
        self.assertEqual((result.slot_id, result.offer_ref), ("slot-1", "offer-001"))
        self.assertTrue(result.requires_second_click)
        self.assertEqual(result.sender_digest, sender_digest())
        self.assertNotIn(SENDER, repr(result))

    def test_same_meta_message_is_deterministic_for_idempotency(self):
        self.assertEqual(self.evaluate(), self.evaluate())

    def test_expired_offer_refused(self):
        raw, sig = self.signed()
        with self.assertRaises(V6IntakeRejected):
            self.evaluate(raw=raw, signature=sig, now=self.offer.expires_at)

    def test_changed_offer_ref_refused(self):
        with self.assertRaises(V6IntakeRejected):
            self.evaluate(offer=replace(self.offer, offer_ref="offer-002"))

    def test_changed_sender_digest_refused(self):
        with self.assertRaises(V6IntakeRejected):
            self.evaluate(offer=replace(self.offer, sender_digest="a" * 64))

    def test_invalid_meta_signature_refused(self):
        raw, sig = self.signed()
        with self.assertRaises(V6IntakeRejected):
            self.evaluate(raw=raw, signature=sig[:-1] + ("0" if sig[-1] != "0" else "1"))

    def test_wrong_sender_refused(self):
        raw, sig = self.signed(sender="5511888888888")
        with self.assertRaises(V6IntakeRejected):
            self.evaluate(raw=raw, signature=sig)

    def test_second_slot_binds_to_correct_option(self):
        choice = build_v6_slot_menu(self.offer, digest_key=DIGEST_KEY)["choice_ids"][1]
        raw, sig = self.signed(choice=choice)
        self.assertEqual(self.evaluate(raw=raw, signature=sig).slot_id, "slot-2")

    def test_disabled_by_default(self):
        with self.assertRaises(V6IntakeRejected):
            self.evaluate(enabled=False)


if __name__ == "__main__":
    unittest.main()
