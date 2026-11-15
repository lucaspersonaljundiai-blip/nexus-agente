"""Fail-closed decision gate for reconciling a used finite TEST custody.

This module has no SQL, network calls, provider calls or side effects.
The private executor must supply evidence from the same run and operation.
"""
from dataclasses import dataclass
from enum import Enum


class Decision(str, Enum):
    HOLD = "HOLD_RECONCILIATION_REQUIRED"
    READY = "READY_FOR_ATOMIC_CLOSE"
    CLOSED = "CLOSED_VERIFIED"


@dataclass(frozen=True)
class UsedCustodyEvidence:
    run_id: str
    operation_ref: str
    booking_run_id: str
    booking_operation_ref: str
    calendar_run_id: str
    calendar_operation_ref: str
    remote_result: str  # MATCH, NOT_FOUND_AT_CHECK_TIME, UNKNOWN
    relay_off_verified: bool
    active_leases: int | None
    fence_state: str
    close_receipt_verified: bool = False


def classify_used_custody(e: UsedCustodyEvidence) -> Decision:
    """Do not confuse an expired window with a closed fence.

    Remote UNKNOWN or a negative search is never permission to retry WRITE.
    The caller must still perform an independently reviewed, idempotent,
    compare-and-swap closure and read back CLOSED in a new transaction.
    """
    if not e.run_id or not e.operation_ref:
        return Decision.HOLD
    if any(value != expected for value, expected in (
        (e.booking_run_id, e.run_id),
        (e.calendar_run_id, e.run_id),
        (e.booking_operation_ref, e.operation_ref),
        (e.calendar_operation_ref, e.operation_ref),
    )):
        return Decision.HOLD
    if e.remote_result not in ("MATCH", "NOT_FOUND_AT_CHECK_TIME"):
        return Decision.HOLD
    if not e.relay_off_verified or e.active_leases != 0:
        return Decision.HOLD
    if e.fence_state == "CLOSED" and e.close_receipt_verified:
        return Decision.CLOSED
    if e.fence_state != "RUNNING" or e.close_receipt_verified:
        return Decision.HOLD
    return Decision.READY
