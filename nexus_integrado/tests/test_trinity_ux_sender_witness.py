"""Pure offline wrapper checks. No Meta, PostgreSQL, Calendar, Render or patient IDs.

The fake validator models only the conservative ID/shape subset relevant to
these tests. Real sender compatibility still requires executing PR #101's
actual validate_slot_payload against the exact same payloads and pinned SHA.
"""
from __future__ import annotations

from copy import deepcopy
import re
import unicodedata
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


    def test_same_visible_title_in_two_buttons_rejected(self):
        offer = button_menu(2)
        replies = offer["interactive"]["action"]["buttons"]
        replies[1]["reply"]["title"] = replies[0]["reply"]["title"]
        self.assertTrue(audit_slot_flow(offer, confirmation()).meets_literal_two_taps)
        verdict = self.check(offer)
        self.assertTrue(verdict.sender_shape_passed)
        self.assertEqual(verdict.reason, "offer_ambiguous_visible_titles")
        self.assertIsNone(verdict.tap_audit)
        self.assertFalse(verdict.compatible_offline)

    def test_same_visible_title_in_three_buttons_rejected(self):
        offer = button_menu(3)
        replies = offer["interactive"]["action"]["buttons"]
        replies[2]["reply"]["title"] = replies[0]["reply"]["title"]
        self.assertEqual(self.check(offer).reason, "offer_ambiguous_visible_titles")

    def test_same_visible_title_in_list_rejected(self):
        offer = list_menu(5)
        rows = offer["interactive"]["action"]["sections"][0]["rows"]
        rows[2]["title"] = rows[0]["title"]
        verdict = self.check(offer)
        self.assertEqual(verdict.reason, "offer_ambiguous_visible_titles")
        self.assertFalse(verdict.meets_two_decisions)

    def test_duplicate_confirmation_labels_rejected(self):
        confirm = confirmation()
        replies = confirm["interactive"]["action"]["buttons"]
        replies[1]["reply"]["title"] = "Confirmar"
        verdict = self.check(button_menu(2), confirm)
        self.assertEqual(verdict.reason, "confirmation_ambiguous_visible_titles")
        self.assertFalse(verdict.compatible_offline)

    def test_title_normalization_rejects_case_and_whitespace(self):
        offer = button_menu(2)
        replies = offer["interactive"]["action"]["buttons"]
        replies[1]["reply"]["title"] = " hORA 0 "
        self.assertEqual(self.check(offer).reason, "offer_ambiguous_visible_titles")

    def test_distinct_titles_keep_two_touches(self):
        verdict = self.check(button_menu(3))
        self.assertTrue(verdict.compatible_offline)
        self.assertEqual(verdict.tap_audit.minimum_physical_taps, 2)

    def test_distinct_titles_keep_list_three_touches(self):
        verdict = self.check(list_menu(5))
        self.assertTrue(verdict.compatible_offline)
        self.assertEqual(verdict.tap_audit.minimum_physical_taps, 3)

    def test_sender_error_precedes_ambiguous_title_check(self):
        offer = button_menu(2)
        replies = offer["interactive"]["action"]["buttons"]
        replies[1]["reply"]["title"] = replies[0]["reply"]["title"]
        replies[1]["reply"]["id"] = replies[0]["reply"]["id"]
        self.assertEqual(self.check(offer).reason, "offer_sender_rejected")

    def test_ambiguous_titles_do_not_mutate_inputs(self):
        offer, confirm = button_menu(2), confirmation()
        offer["interactive"]["action"]["buttons"][1]["reply"]["title"] = "Hora 0"
        saved = deepcopy((offer, confirm))
        self.check(offer, confirm)
        self.assertEqual((offer, confirm), saved)

    def test_false_return_validator_precedes_ambiguous_title_check(self):
        offer = button_menu(2)
        offer["interactive"]["action"]["buttons"][1]["reply"]["title"] = "Hora 0"
        verdict = witness_sender_then_ux(offer, confirmation(), validate_sender=lambda _: False)
        self.assertEqual(verdict.reason, "offer_validator_returned_value")

    def test_nfc_nfd_button_labels_rejected(self):
        offer = button_menu(2)
        replies = offer["interactive"]["action"]["buttons"]
        replies[0]["reply"]["title"] = "Clínica 09:00"
        replies[1]["reply"]["title"] = unicodedata.normalize("NFD", "Clínica 09:00")
        self.assertNotEqual(replies[0]["reply"]["title"], replies[1]["reply"]["title"])
        verdict = self.check(offer)
        self.assertTrue(verdict.sender_shape_passed)
        self.assertEqual(verdict.reason, "offer_ambiguous_visible_titles")
        self.assertFalse(verdict.compatible_offline)

    def test_nfc_nfd_list_row_labels_rejected(self):
        offer = list_menu(5)
        rows = offer["interactive"]["action"]["sections"][0]["rows"]
        rows[0]["title"] = "Revisão 09:00"
        rows[3]["title"] = unicodedata.normalize("NFD", "Revisão 09:00")
        verdict = self.check(offer)
        self.assertEqual(verdict.reason, "offer_ambiguous_visible_titles")
        self.assertFalse(verdict.meets_two_decisions)

    def test_nfc_nfd_confirmation_labels_rejected(self):
        confirm = confirmation()
        buttons = confirm["interactive"]["action"]["buttons"]
        buttons[1]["reply"]["title"] = "Revisão"
        buttons.append({"type": "reply", "reply": {"id": slot_id(52),
            "title": unicodedata.normalize("NFD", "Revisão")}})
        # Explicit Confirmar remains present, so this tests only ambiguity.
        self.assertTrue(audit_slot_flow(button_menu(2), confirm).meets_literal_two_taps)
        verdict = self.check(button_menu(2), confirm)
        self.assertEqual(verdict.reason, "confirmation_ambiguous_visible_titles")
        self.assertFalse(verdict.compatible_offline)

    def test_nfc_different_accents_remain_distinct(self):
        offer = button_menu(2)
        replies = offer["interactive"]["action"]["buttons"]
        replies[0]["reply"]["title"] = "Clínica 09:00"
        replies[1]["reply"]["title"] = "Clínica 10:00"
        self.assertTrue(self.check(offer).compatible_offline)

    def test_nfc_does_not_apply_compatibility_nfkc(self):
        offer = button_menu(2)
        replies = offer["interactive"]["action"]["buttons"]
        replies[0]["reply"]["title"] = "① horário"
        replies[1]["reply"]["title"] = "1 horário"
        self.assertTrue(self.check(offer).compatible_offline)

    def test_nfc_nfd_rejection_does_not_mutate_input(self):
        offer = button_menu(2)
        replies = offer["interactive"]["action"]["buttons"]
        replies[0]["reply"]["title"] = "Clínica 09:00"
        replies[1]["reply"]["title"] = unicodedata.normalize("NFD", "Clínica 09:00")
        confirm = confirmation()
        originals = deepcopy((offer, confirm))
        self.check(offer, confirm)
        self.assertEqual((offer, confirm), originals)

if __name__ == "__main__":
    unittest.main()
