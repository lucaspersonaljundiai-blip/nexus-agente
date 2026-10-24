import unittest
from dataclasses import replace
from trinity_service_selection_order_contract import (
    SelectionHead, SelectionIntent, review_service_selection,
)


class SelectionOrderTests(unittest.TestCase):
    def setUp(self):
        self.head = SelectionHead("clinic", "channel", "contact", "request", "menu", 0)
        self.a = SelectionIntent("clinic", "channel", "contact", "request", "menu", 0, "event-A", "service-A")
        self.b = replace(self.a, ingress_ref="event-B", service_ref="service-B")

    def test_first_is_only_tentative(self):
        action, head = review_service_selection(self.head, self.a)
        self.assertEqual((action, head.state, head.revision), ("tentative", "tentative", 1))
        self.assertEqual(self.head.state, "open")

    def test_replay_is_idempotent(self):
        _, head = review_service_selection(self.head, self.a)
        self.assertEqual(review_service_selection(head, self.a), ("replay_no_permission", head))

    def test_delivered_b_then_a_is_ambiguous(self):
        _, head = review_service_selection(self.head, self.b)
        action, out = review_service_selection(head, self.a)
        self.assertEqual((action, out.state, out.service_ref), ("ambiguous_no_offer", "ambiguous", "service-B"))

    def test_delivered_a_then_b_is_ambiguous(self):
        _, head = review_service_selection(self.head, self.a)
        action, out = review_service_selection(head, self.b)
        self.assertEqual((action, out.state, out.service_ref), ("ambiguous_no_offer", "ambiguous", "service-A"))

    def test_ambiguous_cannot_be_cleared_by_replay(self):
        _, head = review_service_selection(self.head, self.a)
        _, ambiguous = review_service_selection(head, self.b)
        self.assertEqual(review_service_selection(ambiguous, self.a), ("replay_no_permission", ambiguous))
        self.assertEqual(review_service_selection(ambiguous, self.b), ("needs_new_challenge", ambiguous))

    def test_cross_clinic_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "binding"):
            review_service_selection(self.head, replace(self.a, clinic_id="other"))

    def test_cross_channel_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "binding"):
            review_service_selection(self.head, replace(self.a, channel_ref="other"))

    def test_cross_contact_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "binding"):
            review_service_selection(self.head, replace(self.a, contact_ref="other"))

    def test_cross_request_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "binding"):
            review_service_selection(self.head, replace(self.a, request_ref="other"))

    def test_different_menu_challenge_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "challenge"):
            review_service_selection(self.head, replace(self.a, menu_ref="other"))

    def test_stale_revision_when_menu_open_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "revision"):
            review_service_selection(self.head, replace(self.a, expected_revision=1))

    def test_future_revision_is_rejected(self):
        _, head = review_service_selection(self.head, self.a)
        with self.assertRaisesRegex(ValueError, "future"):
            review_service_selection(head, replace(self.b, expected_revision=999))

    def test_same_event_different_service_is_rejected(self):
        _, head = review_service_selection(self.head, self.a)
        with self.assertRaisesRegex(ValueError, "different service"):
            review_service_selection(head, replace(self.a, service_ref="modified"))

    def test_missing_menu_challenge_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "malformed binding"):
            review_service_selection(self.head, replace(self.a, menu_ref=""))

    def test_boolean_revision_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "expected revision"):
            review_service_selection(self.head, replace(self.a, expected_revision=True))

    def test_malformed_head_rejected(self):
        with self.assertRaisesRegex(ValueError, "inconsistent head"):
            review_service_selection(replace(self.head, state="tentative"), self.a)


if __name__ == "__main__":
    unittest.main()
