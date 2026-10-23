"""Non-deployed integration boundary for a fictitious booking.

This is NOT a PostgreSQL implementation or a Google Calendar client.
It composes injectable durable claims and Calendar attempts, refusing
confirmation without a committed, correlated success. No external I/O here.
"""
from dataclasses import dataclass
from typing import Protocol, Literal

State = Literal["applied", "conflict", "rejected", "unknown"]

@dataclass(frozen=True)
class Outcome:
    state: State
    booking_id: str
    event_id: str | None = None

class DurableBookingStore(Protocol):
    def claim(self, booking_id: str, slot_key: str) -> bool:
        """Atomically reserve a unique slot and booking ID, or return False."""
    def finalize(self, booking_id: str, state: State, event_id: str | None) -> bool:
        """Commit state and correlation durably; return False on uncertainty."""

class CalendarWriter(Protocol):
    def attempt(self, booking_id: str) -> Outcome:
        """Attempt at most one mutation; never auto-retry unknown results."""

def coordinate_booking(booking_id: str, slot_key: str,
                       store: DurableBookingStore, writer: CalendarWriter) -> Outcome:
    if not booking_id or not slot_key:
        raise ValueError("booking and slot identifiers are required")
    # A losing worker must not call the external provider.
    if not store.claim(booking_id, slot_key):
        return Outcome("conflict", booking_id)
    try:
        outcome = writer.attempt(booking_id)
        if outcome.booking_id != booking_id or outcome.state not in (
            "applied", "conflict", "rejected", "unknown"
        ) or (outcome.state == "applied" and not outcome.event_id):
            outcome = Outcome("unknown", booking_id)
    except Exception:
        # Provider may have applied a mutation before the exception.
        outcome = Outcome("unknown", booking_id)
    try:
        committed = store.finalize(booking_id, outcome.state, outcome.event_id)
    except Exception:
        committed = False
    if not committed:
        return Outcome("unknown", booking_id)
    return outcome

def may_confirm_patient(outcome: Outcome) -> bool:
    """Only the caller's durably finalized applied outcome permits confirmation."""
    return outcome.state == "applied" and bool(outcome.event_id)
