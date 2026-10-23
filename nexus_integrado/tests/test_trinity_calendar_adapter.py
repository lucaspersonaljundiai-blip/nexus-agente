"""Synthetic adapter tests; no network or database access."""
import unittest
from trinity_calendar_adapter import CandidateWriterAdapter

class Intent:
    booking_id = "booking1"
    event_id = "event1"

class Candidate:
    def __init__(self, state="applied", event_id="event1", error=False):
        self.state, self.event_id, self.error = state, event_id, error
        self.calls = 0
    def attempt(self, intent):
        self.calls += 1
        if self.error:
            raise TimeoutError()
        return type("Result", (), {"state": self.state, "event_id": self.event_id})()

class AdapterTests(unittest.TestCase):
    def test_matched_result(self):
        result = CandidateWriterAdapter(Candidate(), Intent()).attempt("booking1")
        self.assertEqual((result.state, result.event_id), ("applied", "event1"))
    def test_wrong_booking_never_calls_candidate(self):
        candidate = Candidate()
        result = CandidateWriterAdapter(candidate, Intent()).attempt("other")
        self.assertEqual(result.state, "rejected")
        self.assertEqual(candidate.calls, 0)
    def test_wrong_event_fails_closed(self):
        result = CandidateWriterAdapter(Candidate(event_id="foreign"), Intent()).attempt("booking1")
        self.assertEqual(result.state, "unknown")
    def test_transport_error_fails_closed(self):
        result = CandidateWriterAdapter(Candidate(error=True), Intent()).attempt("booking1")
        self.assertEqual(result.state, "unknown")
    def test_conflict_not_confirmed(self):
        result = CandidateWriterAdapter(Candidate(state="conflict"), Intent()).attempt("booking1")
        self.assertEqual(result.state, "conflict")
        self.assertIsNone(result.event_id)

if __name__ == "__main__":
    unittest.main()
