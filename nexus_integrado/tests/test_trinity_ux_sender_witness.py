"""Pure offline wrapper checks. No Meta, PostgreSQL, Calendar, Render or patient IDs.

The fake validator models only the conservative ID/shape subset relevant to
these tests. Real sender compatibility still requires executing PR #101's
actual validate_slot_payload against the exact same payloads and pinned SHA.
"""
from __future__ import annotations

from copy import deepcopy
import re
import unittest

from nexus_integrado.trinity_ux_sender_witness import witness_sender_then_ux
from nexus_integrado.trinity_ux_tap_audit import audit_slot_flow

ID = re.compile(r"NXS1\.[0-9a-f]{64}\Z")


def slot_id(i: int) -> str:
    return f"NXS1.{i:064x}"


def button_menu(n: int) -> dict:
    return {"type": "interactive", "interactive": {"type": "button",
        "body": {"text": "Horarios ficticios"}, "action": {"buttons": [
            {"type": "reply", "reply": {"id": slot_id(i), "title": f"Hora {i}"}}
            for i in range(n)]}}}


def list_menu(n: int) -> dict:
    return {"type": "interactive", "interactive": {"type": "list",
        "body": {"text": "Horarios ficticios"}, "action": {"button": "Ver horarios",
            "sections": [{"title": "Disponibilidade", "rows": [
                {"id": slot_id(i), "title": f"Hora {i}"} for i in range(n)]}]} }}


def confirmation() -> dict:
    return {"type": "interactive", "interactive": {"type": "button",
        "body": {"text": "Confirma?"}, "action": {"buttons": [
            {"type": "reply", "reply": {"id": slot_id(50), "title": "Confirmar"}},
            {"type": "reply", "reply": {"id": slot_id(51), "title": "Voltar"}}]}}}


def strict_sender_subset(payload: dict) -> None:
    if type(payload) is not dict or set(payload) != {"type", "interactive"} or payload["type"] != "interactive":
        raise ValueError("payload keys")
    body = payload["interactive"].get("body")
    if not isinstance(body, dict) or not isinstance(body.get("text"), str) or not body["text"].strip():
        raise ValueError("missing body")
    obj = payload["interactive"]
    if obj.get("type") == "button":
        choices = obj["action"]["buttons"]
        if not 1 <= len(choices) <= 3:
            raise ValueError("buttons")
        ids = [x["reply"]["id"] for x in choices]
    elif obj.get("type") == "list":
        sections = obj["action"]["sections"]
        if len(sections) != 1 or not sections[0].get("title"):
            raise ValueError("sections")
        ids = [x["id"] for x in sections[0]["rows"]]
    else:
        raise ValueError("kind")
    if any(type(x) is not str or ID.fullmatch(x) is None for x in ids) or len(ids) != len(set(ids)):
        raise ValueError("invalid/duplicated IDs")


class UXSenderWitnessTests(unittest.TestCase):
    def check(self, offer, confirm=None, **kw):
        return witness_sender_then_ux(offer, confirmation() if confirm is None else confirm,
                                      validate_sender=strict_sender_subset, **kw)

    def test_valid_two_button_touches(self):
        verdict = self.check(button_menu(2))
        self.assertTrue(verdict.compatible_offline)
        self.assertTrue(verdict.meets_literal_two_taps)
        self.assertEqual(verdict.tap_audit.minimum_physical_taps, 2)

    def test_valid_five_slot_list_three_touches(self):
        verdict = self.check(list_menu(5))
        self.assertTrue(verdict.compatible_offline)
        self.assertFalse(verdict.meets_literal_two_taps)
        self.assertTrue(verdict.meets_two_decisions)
        self.assertEqual(verdict.tap_audit.minimum_physical_taps, 3)

    def test_false_positive_bad_offer_id_is_blocked(self):
        offer = button_menu(2)
        offer["interactive"]["action"]["buttons"][0]["reply"]["id"] = "BAD_SLOT_ID"
        self.assertTrue(audit_slot_flow(offer, confirmation()).meets_literal_two_taps)
        verdict = self.check(offer)
        self.assertFalse(verdict.compatible_offline)
        self.assertEqual(verdict.reason, "offer_sender_rejected")
        self.assertFalse(verdict.meets_literal_two_taps)

    def test_false_positive_bad_confirmation_id_is_blocked(self):
        confirm = confirmation()
        confirm["interactive"]["action"]["buttons"][0]["reply"]["id"] = "BAD_CONFIRM_ID"
        self.assertTrue(audit_slot_flow(button_menu(2), confirm).meets_literal_two_taps)
        verdict = self.check(button_menu(2), confirm)
        self.assertEqual(verdict.reason, "confirmation_sender_rejected")
        self.assertFalse(verdict.meets_literal_two_taps)

    def test_navigation_line_rejected_as_sender_slot(self):
        offer = list_menu(8)
        offer["interactive"]["action"]["sections"][0]["rows"].append(
            {"id": "nexus.nav.next.0", "title": "Proxima pagina"})
        self.assertEqual(audit_slot_flow(offer, confirmation()).displayed_options, 8)
        verdict = self.check(offer)
        self.assertEqual(verdict.reason, "offer_sender_rejected")
        self.assertIsNone(verdict.tap_audit)

    def test_duplicate_sender_id_blocked(self):
        offer = button_menu(2)
        offer["interactive"]["action"]["buttons"][1]["reply"]["id"] = slot_id(0)
        self.assertEqual(self.check(offer).reason, "offer_sender_rejected")

    def test_fail_closed_unexpected_sender_error(self):
        def exploding(_):
            raise RuntimeError("simulated integration crash")
        verdict = witness_sender_then_ux(button_menu(2), confirmation(), validate_sender=exploding)
        self.assertEqual(verdict.reason, "offer_sender_rejected")
        self.assertFalse(verdict.compatible_offline)

    def test_fail_closed_on_validator_mutation(self):
        def mutating(payload):
            strict_sender_subset(payload)
            payload["interactive"]["body"]["text"] = "Changed"
        verdict = witness_sender_then_ux(button_menu(2), confirmation(), validate_sender=mutating)
        self.assertEqual(verdict.reason, "offer_validator_mutated_payload")

    def test_missing_validator_not_accepted(self):
        with self.assertRaises(TypeError):
            witness_sender_then_ux(button_menu(2), confirmation(), validate_sender=None)

    def test_invalid_navigation_steps_rejected(self):
        for value in (-1, True, 1.5):
            with self.subTest(value=value):
                verdict = self.check(button_menu(2), navigation_steps=value)
                self.assertFalse(verdict.compatible_offline)
                self.assertEqual(verdict.reason, "invalid_navigation_steps")

    def test_sender_ok_but_ux_rejects_lack_of_confirm_button(self):
        confirm = confirmation()
        confirm["interactive"]["action"]["buttons"][0]["reply"]["title"] = "Aceitar"
        verdict = self.check(button_menu(2), confirm)
        self.assertTrue(verdict.sender_shape_passed)
        self.assertFalse(verdict.compatible_offline)
        self.assertEqual(verdict.reason, "ux_audit_rejected")

    def test_input_not_mutated(self):
        offer, confirm = list_menu(5), confirmation()
        prior = (deepcopy(offer), deepcopy(confirm))
        self.check(offer, confirm)
        self.assertEqual((offer, confirm), prior)


    def test_boolean_false_predicate_on_offer_fails_closed(self):
        # A predicate validator may reject by returning False, not raising.
        verdict = witness_sender_then_ux(button_menu(2), confirmation(),
                                          validate_sender=lambda payload: False)
        self.assertFalse(verdict.compatible_offline)
        self.assertEqual(verdict.reason, "offer_validator_returned_value")

    def test_boolean_false_predicate_on_confirmation_fails_closed(self):
        def reject_confirm(payload):
            if payload["interactive"]["body"]["text"] == "Confirma?":
                return False
            strict_sender_subset(payload)
        verdict = witness_sender_then_ux(button_menu(2), confirmation(),
                                          validate_sender=reject_confirm)
        self.assertFalse(verdict.compatible_offline)
        self.assertEqual(verdict.reason, "confirmation_validator_returned_value")

    def test_boolean_true_predicate_on_offer_fails_closed(self):
        verdict = witness_sender_then_ux(button_menu(2), confirmation(),
                                          validate_sender=lambda payload: True)
        self.assertFalse(verdict.compatible_offline)
        self.assertEqual(verdict.reason, "offer_validator_returned_value")


if __name__ == "__main__":
    unittest.main()
