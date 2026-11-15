"""V6 real-booking orchestration boundary (not a simulation).

The injected private adapters MUST implement durable idempotency and ownership
checks in PostgreSQL, and Calendar event lookup by deterministic operation key.
No external provider call happens on import. Do not wire this to a public route
until private adapter contracts and tests have been reviewed.
"""
from dataclasses import dataclass
from enum import Enum
import re


class BookingState(str, Enum):
    CONFIRMED = "CONFIRMED"
    PENDING_RECONCILIATION = "PENDING_RECONCILIATION"
    REFUSED = "REFUSED"


@dataclass(frozen=True)
class BookingRequest:
    run_id: str
    clinic_id: str
    patient_ref: str
    professional_id: str
    slot_id: str
    operation_ref: str


def schedule_real_booking(request, *, admission, ledger, calendar):
    """Coordinate an actual durable booking and remote event, fail closed.

    admission.authorize(req) verifies live DB clock/fence/lease/consent.
    ledger.claim(req) atomically reserves the slot and returns CLAIMED,
        CONFIRMED, or PENDING; unique keys: clinic+slot and operation_ref.
    calendar.lookup(req) returns ('FOUND', event_id), ('ABSENT_VERIFIED', None)\n        or ('UNKNOWN', None), based on a complete authorized readback.\n    calendar.verify_binding(req, event_id) MUST independently verify the\n        remote event's calendar, run and operation identity before CONFIRM.
    calendar.create(req) sends exactly one authorized provider WRITE.
    ledger.confirm(req, event_id) persists provider receipt idempotently.
    Any uncertain provider outcome stays PENDING; NEVER retry create.
    """
    if not isinstance(request, BookingRequest) or not all(
        isinstance(v, str) and 1 <= len(v) <= 256
        for v in vars(request).values()
    ) or not re.fullmatch(r"nia-pilot-[0-9]{8}-v6(?:-[a-z0-9]{4,20})?", request.run_id):
        return BookingState.REFUSED
    try:
        if admission.authorize(request) is not True:
            return BookingState.REFUSED
        claim = ledger.claim(request)
    except Exception:
        return BookingState.PENDING_RECONCILIATION
    if claim == "CONFIRMED":
        # Never trust a local confirmation without independently proving the
        # remote event belongs to this exact operation and calendar.
        try:
            existing = calendar.lookup(request)
            if (isinstance(existing, tuple) and len(existing) == 2
                    and existing[0] == "FOUND"
                    and isinstance(existing[1], str) and existing[1]
                    and calendar.verify_binding(request, existing[1]) is True):
                return BookingState.CONFIRMED
        except Exception:
            pass
        return BookingState.PENDING_RECONCILIATION
    if claim != "CLAIMED":
        return BookingState.PENDING_RECONCILIATION
    # An uncertain readback cannot justify a new WRITE.
    try:
        existing = calendar.lookup(request)
    except Exception:
        return BookingState.PENDING_RECONCILIATION
    if existing == ('ABSENT_VERIFIED', None):
        # Only an explicit, complete verified absence permits first WRITE.
        # The ledger must atomically mark WRITE_ATTEMPTED before network I/O.
        try:
            if ledger.mark_write_attempted(request) is not True:
                return BookingState.PENDING_RECONCILIATION
        except Exception:
            return BookingState.PENDING_RECONCILIATION
        try:
            event_id = calendar.create(request)
        except Exception:
            return BookingState.PENDING_RECONCILIATION
    elif (isinstance(existing, tuple) and len(existing) == 2
          and existing[0] == 'FOUND' and isinstance(existing[1], str)
          and existing[1]):
        event_id = existing[1]
    else:
        return BookingState.PENDING_RECONCILIATION
    if not isinstance(event_id, str) or not event_id:
        return BookingState.PENDING_RECONCILIATION
    try:
        if calendar.verify_binding(request, event_id) is not True:
            return BookingState.PENDING_RECONCILIATION
        if ledger.confirm(request, event_id) is True:
            return BookingState.CONFIRMED
    except Exception:
        pass
    return BookingState.PENDING_RECONCILIATION
