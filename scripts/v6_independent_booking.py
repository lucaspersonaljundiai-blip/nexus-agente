"""Independent V6 booking entrypoint. No provider calls until adapters are injected.

Adapters are private capabilities, never constructed from user-controlled input.
The gate must be evaluated again under the database admission lock at runtime.
"""
from dataclasses import dataclass
from enum import Enum
from .v6_independent_gate import Decision, V6WriteGate, decide_write


class Outcome(str, Enum):
    CONFIRMED = "CONFIRMED"
    PENDING = "PENDING_RECONCILIATION"
    DENIED = "DENIED"


@dataclass(frozen=True)
class Request:
    run_id: str
    clinic_id: str
    operation_ref: str
    slot_id: str


def execute(req: Request, gate: V6WriteGate, *, admission, ledger, calendar, fresh_slot_precheck=None) -> Outcome:
    if not isinstance(req, Request) or not all(
        isinstance(v, str) and v and len(v) <= 128 for v in vars(req).values()
    ):
        return Outcome.DENIED
    if type(gate) is not V6WriteGate or req.run_id != gate.run_id or decide_write(gate) is not Decision.ALLOW:
        return Outcome.DENIED
    try:
        # This must be a fresh, atomic private DB authorization, not a cached flag.
        if admission.authorize_under_lock(req) is not True:
            return Outcome.DENIED
        state = ledger.claim_once(req)
        if state not in ("CLAIMED", "ALREADY_CLAIMED", "CONFIRMED"):
            return Outcome.PENDING
        # The durable provider lease commits BEFORE any Calendar GET/POST and
        # is released only after the entire remote readback flow unwinds.
        # A crash leaves its ACTIVE row in PostgreSQL, blocking closure.
        with ledger.provider_lease(req) as lease_ref:
            # Even a persisted CONFIRMED requires remote ownership readback.
            lookup = calendar.lookup_operation(req)
            if (isinstance(lookup, tuple) and len(lookup) == 2
                    and lookup[0] == "FOUND" and isinstance(lookup[1], str)
                    and lookup[1] and calendar.verify_operation(req, lookup[1]) is True):
                return Outcome.CONFIRMED if ledger.confirm_once(req, lookup[1]) is True else Outcome.PENDING
            if lookup != ("ABSENT_VERIFIED", None) or state != "CLAIMED":
                return Outcome.PENDING
            # Re-read Google BUSY state for the approved time before marking
            # an irreversible provider attempt. The offer's original read
            # could be stale after the two WhatsApp confirmation clicks.
            # Do not perform this network I/O under a database transaction.
            if fresh_slot_precheck is not None:
                if (not callable(fresh_slot_precheck)
                        or fresh_slot_precheck(req) is not True):
                    return Outcome.DENIED
            # Persist an irreversible attempt before any external WRITE.
            if ledger.mark_write_attempt_once(req) is not True:
                return Outcome.PENDING
            # The preflight authorization may have expired during the remote GET.
            # Recheck private authority after the durable WRITE_ATTEMPTED commit.
            if admission.authorize_under_lock(req) is not True:
                return Outcome.PENDING
            if ledger.provider_lease_active_under_lock(req, lease_ref) is not True:
                return Outcome.PENDING
            # The Calendar adapter must bind its final prewrite guard to this
            # exact durable lease, not only to an earlier run-wide snapshot.
            event_id = calendar.create_once(req, lease_ref)
            if (not isinstance(event_id, str) or not event_id
                    or calendar.verify_operation(req, event_id) is not True):
                return Outcome.PENDING
            return Outcome.CONFIRMED if ledger.confirm_once(req, event_id) is True else Outcome.PENDING
    except Exception:
        # Unknown remote outcome never authorizes retry.
        return Outcome.PENDING
