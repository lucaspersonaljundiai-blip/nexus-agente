"""Pure Meta Cloud API payload tests for V6. No network or patient data."""
import unittest
from datetime import datetime, timedelta, timezone
from copy import deepcopy

from scripts.v6_meta_outbound_payload import (
    build_v6_meta_button_payload, V6MetaOutboundUnavailable,
)
from scripts.v6_reused_menus import V6Offer, build_v6_slot_menu
from scripts.v6_whatsapp_confirmation import build_confirmation_menu

_RECIPIENT = "5511999999999"
_KEY = b"v6-fake-hmac-" + b"x" * 32


class V6MetaOutboundPayloadTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 11, 16, 15, tzinfo=timezone.utc)
        self.offer = V6Offer(
            "nia-v6-ci-payload", "clinic-ci", "a" * 64,
            "ci-offer", self.now + timedelta(minutes=8),
            (("slot-1", "2026-11-17T10:00:00-03:00"),
             ("slot-2", "2026-11-17T11:00:00-03:00")))
        self.first = build_v6_slot_menu(self.offer, digest_key=_KEY)

    def payload(self, menu=None, *, recipient=_RECIPIENT):
        return build_v6_meta_button_payload(
            self.first if menu is None else menu, recipient=recipient,
            allowed_recipient=_RECIPIENT)

    def test_first_click_exact_meta_button_body_with_real_nia_titles(self):
        body = self.payload()
        self.assertEqual(body["type"], "interactive")
        self.assertEqual(body["interactive"]["type"], "button")
        self.assertEqual(body["interactive"]["body"]["text"], self.first["body"])
        self.assertEqual(body["to"], _RECIPIENT)
        ids = [b["reply"]["id"] for b in body["interactive"]["action"]["buttons"]]
        self.assertEqual(ids, self.first["choice_ids"])
        self.assertEqual([b["reply"]["title"] for b in
                          body["interactive"]["action"]["buttons"]],
                         ["17/11 às 10:00", "17/11 às 11:00"])
        self.assertNotIn("booking_performed", body)
        self.assertNotIn("send_performed", body)

    def test_second_click_uses_distinct_hmac_bound_button(self):
        second = build_confirmation_menu(
            self.offer, "slot-1", "b" * 64, digest_key=_KEY,
            now=self.now)
        payload = self.payload(second)
        buttons = payload["interactive"]["action"]["buttons"]
        self.assertEqual(len(buttons), 1)
        self.assertEqual(buttons[0]["reply"]["title"], "Confirmar horario")
        self.assertNotIn(buttons[0]["reply"]["id"],
                         self.first["choice_ids"])

    def test_recipient_must_match_private_test_allowlist(self):
        for target in ("", "5511888888888", "0123", "whatsapp", None):
            with self.assertRaises(V6MetaOutboundUnavailable):
                self.payload(recipient=target)

    def test_reject_modified_unbound_button_token(self):
        invalid = deepcopy(self.first)
        invalid["buttons"][0]["id"] = "nexus.nav.next.0"
        invalid["choice_ids"][0] = "nexus.nav.next.0"
        with self.assertRaises(V6MetaOutboundUnavailable):
            self.payload(invalid)
        invalid = deepcopy(self.first)
        invalid["buttons"][0]["id"] = "NXS6." + "g" * 64
        invalid["choice_ids"][0] = "NXS6." + "g" * 64
        with self.assertRaises(V6MetaOutboundUnavailable):
            self.payload(invalid)

    def test_reject_mismatched_choice_ids_and_duplicates(self):
        invalid = deepcopy(self.first)
        invalid["choice_ids"][0] = "NXS6."+"0"*64
        with self.assertRaises(V6MetaOutboundUnavailable):
            self.payload(invalid)
        invalid = deepcopy(self.first)
        invalid["buttons"][1]["id"] = invalid["buttons"][0]["id"]
        invalid["choice_ids"][1] = invalid["choice_ids"][0]
        with self.assertRaises(V6MetaOutboundUnavailable):
            self.payload(invalid)

    def test_reject_pagination_pending_approved_nav_handling(self):
        expanded = V6Offer(
            self.offer.run_id, self.offer.clinic_id, self.offer.sender_digest,
            self.offer.offer_ref, self.offer.expires_at,
            self.offer.options + (
                ("slot-3", "2026-11-17T12:00:00-03:00"),
                ("slot-4", "2026-11-17T13:00:00-03:00")))
        menu = build_v6_slot_menu(expanded, digest_key=_KEY)
        self.assertEqual(menu["kind"], "list")
        with self.assertRaises(V6MetaOutboundUnavailable):
            self.payload(menu)

    def test_draft_cannot_claim_it_was_sent_or_booked(self):
        for flag in ("send_performed", "booking_performed", "does_not_confirm"):
            bad = deepcopy(self.first)
            bad[flag] = True if flag != "does_not_confirm" else False
            with self.assertRaises(V6MetaOutboundUnavailable):
                self.payload(bad)

    def test_button_text_too_long_is_denied(self):
        bad = deepcopy(self.first)
        bad["buttons"][0]["title"] = "I" * 21
        with self.assertRaises(V6MetaOutboundUnavailable):
            self.payload(bad)


if __name__ == "__main__":
    unittest.main()
