"""Synthetic UX checks, without Meta, Render, PostgreSQL or appointments."""
import unittest

from nexus_integrado.trinity_ux_tap_audit import audit_slot_flow


def buttons(count):
    return {"type": "interactive", "interactive": {"type": "button",
        "body": {"text": "Escolha um horario ficticio"}, "action": {
        "buttons": [{"type": "reply", "reply": {"id": f"NXS1.{i:064x}", "title": f"Horario {i}"}}
                    for i in range(count)]}}}


def listing(count):
    return {"type": "interactive", "interactive": {"type": "list",
        "body": {"text": "Escolha um horario ficticio"}, "action": {
        "button": "Ver horarios", "sections": [{"title": "Opcoes disponiveis", "rows": [
            {"id": f"NXS1.{i:064x}", "title": f"Horario {i}"} for i in range(count)]}]}}}


def confirm():
    return {"type": "interactive", "interactive": {"type": "button",
        "body": {"text": "Confirma este horario ficticio?"}, "action": {
        "buttons": [{"type": "reply", "reply": {"id": f"NXS1.{40:064x}", "title": "Confirmar"}},
                    {"type": "reply", "reply": {"id": f"NXS1.{41:064x}", "title": "Voltar"}}]}}}


def nav(menu, row_id):
    menu["interactive"]["action"]["sections"][0]["rows"].append(
        {"id": row_id, "title": "Proxima pagina"})
    return menu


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

    def test_navigation_requires_two_touches_per_step(self):
        self.assertEqual(audit_slot_flow(listing(8), confirm(), navigation_steps=1).minimum_physical_taps, 5)

    def test_navigation_row_is_not_a_bookable_option(self):
        v = audit_slot_flow(nav(listing(8), "nexus.nav.next.0"), confirm())
        self.assertEqual((v.displayed_options, v.minimum_physical_taps), (8, 3))

    def test_later_page_requires_explicit_navigation_and_five_touches(self):
        second_page = nav(listing(1), "nexus.nav.back.1")
        with self.assertRaises(ValueError):
            audit_slot_flow(second_page, confirm())
        v = audit_slot_flow(second_page, confirm(), navigation_steps=1)
        self.assertEqual((v.displayed_options, v.minimum_physical_taps, v.patient_decisions), (1, 5, 2))

    def test_page_two_requires_two_prior_steps(self):
        menu = nav(listing(1), "nexus.nav.back.2")
        with self.assertRaises(ValueError):
            audit_slot_flow(menu, confirm(), navigation_steps=1)
        self.assertEqual(audit_slot_flow(menu, confirm(), navigation_steps=2).minimum_physical_taps, 7)

    def test_invalid_or_inconsistent_navigation_rows_are_rejected(self):
        for invalid in ("nexus.nav.fake.0", "nexus.nav.back.x"):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                audit_slot_flow(nav(listing(1), invalid), confirm())
        menu = nav(nav(listing(1), "nexus.nav.back.1"), "nexus.nav.next.2")
        with self.assertRaises(ValueError):
            audit_slot_flow(menu, confirm(), navigation_steps=2)

    def test_navigation_only_menu_is_not_a_booking_menu(self):
        menu = listing(1)
        menu["interactive"]["action"]["sections"][0]["rows"] = [
            {"id": "nexus.nav.back.1", "title": "Anterior"}]
        with self.assertRaises(ValueError):
            audit_slot_flow(menu, confirm(), navigation_steps=1)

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

    def test_fixtures_model_deliverable_slot_payloads(self):
        # The PR #101 slot validator requires visible body text and a titled
        # list section. A UX audit of impossible messages is a false positive.
        for payload in (buttons(3), listing(5), confirm()):
            with self.subTest(kind=payload["interactive"]["type"]):
                self.assertTrue(payload["interactive"]["body"]["text"])
        self.assertEqual(listing(5)["interactive"]["action"]["sections"][0]["title"],
                         "Opcoes disponiveis")
        # Match the opaque slot-ID grammar required by PR #101, not dummy IDs.
        import re
        for id_ in [x["reply"]["id"] for x in confirm()["interactive"]["action"]["buttons"]]:
            self.assertRegex(id_, r"\ANXS1\.[0-9a-f]{64}\Z")

    def test_missing_or_empty_visible_body_is_rejected(self):
        for target in ("offer", "confirm"):
            for body in (None, {"text": ""}, {"text": " "}, {"text": "x" * 1025}):
                with self.subTest(target=target, body=str(body)[:15]):
                    first, second = buttons(2), confirm()
                    if target == "offer":
                        if body is None:
                            first["interactive"].pop("body")
                        else:
                            first["interactive"]["body"] = body
                    else:
                        if body is None:
                            second["interactive"].pop("body")
                        else:
                            second["interactive"]["body"] = body
                    with self.assertRaises(ValueError):
                        audit_slot_flow(first, second)

    def test_missing_and_overlong_reply_titles_are_rejected(self):
        for target in ("offer", "confirm"):
            for title in (None, "", " ", "x" * 21):
                with self.subTest(target=target, title=str(title)[:10]):
                    first, second = buttons(2), confirm()
                    reply = (first if target == "offer" else second)[
                        "interactive"]["action"]["buttons"][0]["reply"]
                    if title is None:
                        reply.pop("title")
                    else:
                        reply["title"] = title
                    with self.assertRaises(ValueError):
                        audit_slot_flow(first, second)

    def test_invalid_list_titles_and_labels_are_rejected(self):
        for field in ("button", "section", "row"):
            for title in (None, "", " ", "x" * 25):
                with self.subTest(field=field, title=str(title)[:10]):
                    first = listing(2)
                    action = first["interactive"]["action"]
                    obj, key = ((action, "button") if field == "button" else
                                (action["sections"][0], "title") if field == "section" else
                                (action["sections"][0]["rows"][0], "title"))
                    if title is None:
                        obj.pop(key)
                    else:
                        obj[key] = title
                    with self.assertRaises(ValueError):
                        audit_slot_flow(first, confirm())

    def test_invalid_navigation_count_is_rejected(self):
        for value in (-1, True, 1.5):
            with self.subTest(value=value), self.assertRaises(ValueError):
                audit_slot_flow(buttons(2), confirm(), navigation_steps=value)


if __name__ == "__main__":
    unittest.main()
