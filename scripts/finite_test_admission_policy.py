"""Fail-closed admission policy for a new finite TEST run.

Pure decision layer: caller must enforce this inside the private DB transaction,
under the same locks as its fence/lease/operation admission. No provider calls.
"""
from dataclasses import dataclass
from datetime import datetime
from enum import Enum


class Admission(str, Enum):
    DENY = "DENY"
    RECOVERY_REQUIRED = "RECOVERY_REQUIRED"
    ALLOW = "ALLOW"


@dataclass(frozen=True)
class RunAdmissionSnapshot:
    now: datetime
    opens_at: datetime
    closes_at: datetime
    authority_until: datetime
    fence_state: str
    relay_enabled: bool
    active_leases: int | None
    unresolved_operations: int | None
    prior_run_same_binding_active: bool
    unique_run_id: bool
    isolated_calendar_binding: bool


def decide_new_run(s: RunAdmissionSnapshot) -> Admission:
    """Expiry must block WRITE immediately, regardless of persisted RUNNING.

    Do not treat a new calendar alone as DB isolation. A stale fence or
    unknown remote effect must not authorize a new live run.
    """
    times = (s.now, s.opens_at, s.closes_at, s.authority_until)
    if any(type(t) is not datetime or t.tzinfo is None for t in times):
        return Admission.DENY
    if not s.opens_at <= s.now < s.closes_at < s.authority_until:
        return Admission.DENY
    if not s.unique_run_id or not s.isolated_calendar_binding:
        return Admission.DENY
    if s.active_leases is None or s.unresolved_operations is None:
        return Admission.RECOVERY_REQUIRED
    if s.active_leases != 0 or s.unresolved_operations != 0:
        return Admission.RECOVERY_REQUIRED
    if s.prior_run_same_binding_active:
        return Admission.RECOVERY_REQUIRED
    if s.fence_state != "READY" or not s.relay_enabled:
        return Admission.DENY
    return Admission.ALLOW


def write_allowed(*, now: datetime, closes_at: datetime,
                  authority_until: datetime, fence_state: str,
                  lease_valid: bool, operation_claimed: bool) -> bool:
    """Require a fresh per-write check, never just a previous heartbeat."""
    return (
        all(type(t) is datetime and t.tzinfo is not None
            for t in (now, closes_at, authority_until))
        and now < closes_at and now < authority_until
        and fence_state == "RUNNING"
        and lease_valid is True and operation_claimed is True
    )
