"""Adapter between Trinity's booking coordinator and the isolated Calendar candidate.

Not wired into runtime. Caller must provide a trusted WriteIntent, a validated
CalendarWriteCandidate and a real durable store implementing the coordinator contract.
"""
from dataclasses import dataclass
from trinity_booking_boundary import Outcome

@dataclass
class CandidateWriterAdapter:
    candidate: object
    intent: object

    def attempt(self, booking_id: str) -> Outcome:
        if booking_id != self.intent.booking_id:
            return Outcome("rejected", booking_id)
        try:
            result = self.candidate.attempt(self.intent)
        except Exception:
            return Outcome("unknown", booking_id)
        if (result.state not in ("applied", "conflict", "rejected", "unknown")
                or result.event_id != self.intent.event_id):
            return Outcome("unknown", booking_id)
        return Outcome(result.state, booking_id,
                       result.event_id if result.state == "applied" else None)
