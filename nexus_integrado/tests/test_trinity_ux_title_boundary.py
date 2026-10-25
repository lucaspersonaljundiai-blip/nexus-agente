"""Offline boundary checks for proposed literal two-touch UX on PR #101.

Only checks menu shape from the original planner. It never sends a message,
authenticates slots or confirms an appointment. Two touches also require a
separate confirmed single-tap confirmation stage and a user-approved policy.
"""
from __future__ import annotations

import unittest

from nexus_integrado.nexus_adaptacao.channel_presentation import (
    MenuChoice, plan_interactive_menu,
)


class TrinityUXTitleBoundaryTests(unittest.TestCase):
    @staticmethod
    def plan(count: int, title_len: int) -> dict:
        options = tuple(
            MenuChoice(f"NXS1.{n:064x}", "H" * title_len)
            for n in range(count)
        )
        return plan_interactive_menu("Horarios ficticios", options)

    def test_three_slots_with_twenty_char_titles_are_buttons(self):
        self.assertEqual(self.plan(3, 20)["kind"], "button")

    def test_three_slots_with_twenty_one_char_titles_are_list(self):
        self.assertEqual(self.plan(3, 21)["kind"], "list")

    def test_two_slots_with_twenty_one_char_titles_are_list(self):
        self.assertEqual(self.plan(2, 21)["kind"], "list")

    def test_one_slot_with_twenty_one_char_title_is_list(self):
        self.assertEqual(self.plan(1, 21)["kind"], "list")

    def test_four_slots_with_short_titles_are_list(self):
        self.assertEqual(self.plan(4, 5)["kind"], "list")

    def test_twenty_four_char_title_is_valid_list(self):
        self.assertEqual(self.plan(3, 24)["kind"], "list")

    def test_twenty_five_char_title_is_rejected(self):
        with self.assertRaises(ValueError):
            self.plan(3, 25)

    def test_short_button_menu_does_not_book_or_send(self):
        result = self.plan(3, 8)
        self.assertEqual(result["kind"], "button")
        self.assertTrue(result["does_not_confirm"])
        self.assertFalse(result["booking_performed"])
        self.assertFalse(result["send_performed"])


if __name__ == "__main__":
    unittest.main()
