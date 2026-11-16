import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone

from nexus_integrado.nexus_adaptacao.nia_home_menu import build_home_menu
from scripts.v6_reused_menus import (
    V6Offer, build_v6_slot_menu, resolve_v6_slot_choice,
    existing_nia_home_menu,
)

KEY = b"test-v6-only-key-" + b"k" * 32


class ReusedMenusTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 11, 15, 21, tzinfo=timezone.utc)
        self.offer = V6Offer(
            "nia-v6-test-001", "test-clinic", "a" * 64, "offer-001",
            self.now + timedelta(minutes=5),
            (("slot-1", "2026-11-16T09:00:00+00:00"),
             ("slot-2", "2026-11-16T10:00:00+00:00")),
        )

    def test_reuses_approved_home_menu(self):
        self.assertEqual(existing_nia_home_menu(), build_home_menu())

    def test_slot_menu_reuses_planner_and_brasilia_time(self):
        plan = build_v6_slot_menu(self.offer, digest_key=KEY)
        self.assertEqual(plan["kind"], "button")
        self.assertEqual(plan["buttons"][0]["title"], "16/11 às 06:00")
        self.assertEqual(plan["buttons"][1]["title"], "16/11 às 07:00")
        self.assertFalse(plan["booking_performed"])
        self.assertFalse(plan["send_performed"])
        self.assertTrue(all(b["id"].startswith("NXS6.")
                            for b in plan["buttons"]))

    def test_current_first_click_resolves_but_does_not_confirm(self):
        plan = build_v6_slot_menu(self.offer, digest_key=KEY)
        slot = resolve_v6_slot_choice(self.offer, plan["choice_ids"][0],
                                      digest_key=KEY, now=self.now)
        self.assertEqual(slot, "slot-1")
        self.assertTrue(plan["does_not_confirm"])

    def test_wrong_sender_binding_rejected(self):
        plan = build_v6_slot_menu(self.offer, digest_key=KEY)
        changed = replace(self.offer, sender_digest="b" * 64)
        with self.assertRaises(ValueError):
            resolve_v6_slot_choice(changed, plan["choice_ids"][0],
                                   digest_key=KEY, now=self.now)

    def test_old_generation_offer_rejected(self):
        plan = build_v6_slot_menu(self.offer, digest_key=KEY)
        changed = replace(self.offer, offer_ref="offer-002")
        with self.assertRaises(ValueError):
            resolve_v6_slot_choice(changed, plan["choice_ids"][0],
                                   digest_key=KEY, now=self.now)

    def test_expired_offer_rejected(self):
        plan = build_v6_slot_menu(self.offer, digest_key=KEY)
        with self.assertRaises(ValueError):
            resolve_v6_slot_choice(self.offer, plan["choice_ids"][0],
                                   digest_key=KEY, now=self.offer.expires_at)

    def test_previous_version_choice_rejected(self):
        with self.assertRaises(ValueError):
            resolve_v6_slot_choice(self.offer, "NXS1." + "a" * 64,
                                   digest_key=KEY, now=self.now)

    def test_duplicate_slot_rejected(self):
        dup = replace(self.offer, options=(
            self.offer.options[0], self.offer.options[0]))
        with self.assertRaises(ValueError):
            build_v6_slot_menu(dup, digest_key=KEY)


if __name__ == "__main__":
    unittest.main()
