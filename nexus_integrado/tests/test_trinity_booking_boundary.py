"""Synthetic, network-free tests for the Trinity integration boundary."""
import unittest
from trinity_booking_boundary import Outcome, coordinate_booking, may_confirm_patient

class Store:
    def __init__(self):
        self.slots = set()
        self.records = {}
        self.fail_commit = False
    def claim(self, booking_id, slot_key):
        if slot_key in self.slots or booking_id in self.records:
            return False
        self.slots.add(slot_key)
        self.records[booking_id] = ("claimed", None)
        return True
    def finalize(self, booking_id, state, event_id):
        if self.fail_commit:
            return False
        self.records[booking_id] = (state, event_id)
        return True

class Writer:
    def __init__(self, state="applied", booking_id="b1", event_id="event1", raises=False):
        self.state, self.booking_id, self.event_id, self.raises = state, booking_id, event_id, raises
        self.calls = 0
    def attempt(self, booking_id):
        self.calls += 1
        if self.raises:
            raise TimeoutError("lost provider response")
        return Outcome(self.state, self.booking_id, self.event_id)

class BookingBoundaryTests(unittest.TestCase):
    def test_success_requires_durable_commit(self):
        s, w = Store(), Writer()
        out = coordinate_booking("b1", "clinic:doctor:time", s, w)
        self.assertTrue(may_confirm_patient(out))
        self.assertEqual(s.records["b1"], ("applied", "event1"))
    def test_second_booking_same_slot_does_not_call_provider(self):
        s = Store()
        coordinate_booking("b1", "slot", s, Writer())
        w = Writer(booking_id="b2")
        self.assertEqual(coordinate_booking("b2", "slot", s, w).state, "conflict")
        self.assertEqual(w.calls, 0)
    def test_replay_same_booking_does_not_mutate_again(self):
        s = Store()
        coordinate_booking("b1", "slot", s, Writer())
        w = Writer()
        self.assertFalse(may_confirm_patient(coordinate_booking("b1", "slot", s, w)))
        self.assertEqual(w.calls, 0)
    def test_timeout_does_not_confirm(self):
        s = Store()
        out = coordinate_booking("b1", "slot", s, Writer(raises=True))
        self.assertEqual(out.state, "unknown")
        self.assertFalse(may_confirm_patient(out))
    def test_failed_commit_does_not_confirm(self):
        s = Store()
        s.fail_commit = True
        self.assertFalse(may_confirm_patient(coordinate_booking("b1", "slot", s, Writer())))
    def test_wrong_correlation_does_not_confirm(self):
        s = Store()
        out = coordinate_booking("b1", "slot", s, Writer(booking_id="other"))
        self.assertEqual(out.state, "unknown")
        self.assertFalse(may_confirm_patient(out))
    def test_missing_event_does_not_confirm(self):
        s = Store()
        out = coordinate_booking("b1", "slot", s, Writer(event_id=None))
        self.assertFalse(may_confirm_patient(out))
    def test_rejected_is_not_success(self):
        s = Store()
        out = coordinate_booking("b1", "slot", s, Writer(state="rejected"))
        self.assertFalse(may_confirm_patient(out))

if __name__ == "__main__":
    unittest.main()
