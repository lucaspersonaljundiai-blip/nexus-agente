"""Pure, synthetic UX evidence; not an integration or provider test."""
import unittest

from nexus_integrado.trinity_ux_tap_audit import audit_slot_flow


def buttons(count):
    return {"type": "interactive", "interactive": {"type": "button", "action": {
        "buttons": [{"type": "reply", "reply": {"id": f"NXS1.{i:064x}", "title": f"Horario {i}"}}
                    for i in range(count)]}}}


def listing(count):
    return {"type": "interactive", "interactive": {"type": "list", "action": {
        "button": "Ver horarios", "sections": [{"rows": [
            {"id": f"NXS1.{i:064x}", "title": f"Horario {i}"} for i in range(count)]}]}}


def confirm():
    return {"type": "interactive", "interactive": {"type": "button", "action": {
        "buttons": [{"type": "reply", "reply": {"id": "confirm-id", "title": "Confirmar"}},
                    {"type": "reply", "reply": {"id": "back-id", "title": "Voltar"}}]}}}


class UXAuditTest(unittest.TestCase):
    def test_three_quick_replies_fit_literal_two_taps(self):
        v = audit_slot_flow(buttons(3), confirm())
        self.assertEqual((v.minimum_physical_taps, v.patient_decisions), (2, 2))
        self.assertTrue(v.meets_literal_two_taps)

    def test_five_list_options_require_three_taps(self):
        v = audit_slot_flow(listing(5), confirm())
        self.assertEqual((v.minimum_physical_taps, v.patient_decisions), (3, 2))
        self.assertFalse(v.meets_literal_two_taps)
        self.assertTrue(v.meets_two_decisions)

    def test_long_title_can_force_list_for_two_options(self):
        self.assertEqual(audit_slot_flow(listing(2), confirm()).minimum_physical_taps, 3)

    def test_navigation_counts_extra_taps(self):
        self.assertEqual(audit_slot_flow(listing(8), confirm(), navigation_taps=1).minimum_physical_taps, 4)

    def test_plaintext_confirmation_is_not_accepted(self):
        with self.assertRaises(ValueError):
            audit_slot_flow(listing(5), {"type": "text", "text": {"body": "CONFIRMAR"}})

    def test_confirmation_cannot_be_another_list(self):
        with self.assertRaises(ValueError):
            audit_slot_flow(buttons(3), listing(2))

    def test_missing_confirmation_button_is_rejected(self):
        payload = confirm()
        payload["interactive"]["action"]["buttons"][0]["reply"]["title"] = "OK"
        with self.assertRaises(ValueError):
            audit_slot_flow(buttons(2), payload)

    def test_duplicate_selection_identity_is_rejected(self):
        payload = listing(2)
        payload["interactive"]["action"]["sections"][0]["rows"][1]["id"] = payload["interactive"]["action"]["sections"][0]["rows"][0]["id"]
        with self.assertRaises(ValueError):
            audit_slot_flow(payload, confirm())

    def test_invalid_navigation_count_is_rejected(self):
        for value in (-1, True, 1.5):
            with self.subTest(value=value), self.assertRaises(ValueError):
                audit_slot_flow(buttons(2), confirm(), navigation_taps=value)


if __name__ == "__main__":
    unittest.main()
