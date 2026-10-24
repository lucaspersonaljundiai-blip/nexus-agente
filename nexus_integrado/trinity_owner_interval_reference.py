"""Trinity's offline interval-exclusion reference for NEXUS booking reviews.

This module is a *specification oracle*, NOT a durable booking owner, SQL
constraint, source of availability, or authorization decision. In particular,
passing ``intervals_conflict`` never proves that a concurrently executing
PostgreSQL transaction prevents two claims from being committed. No I/O.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone


@dataclass(frozen=True)
class BufferedInterval:
    """One proposed booking and the buffers used for resource exclusion.

    One clinical professional is treated as a single-capacity resource within
    the clinic even when assigned to multiple units/calendars. That conservative
    rule must be explicitly revised by an authorized business decision if the
    real clinic models parallel capacity differently.
    """

    clinic_id: str
    professional_id: str
    begins_at: datetime
    ends_at: datetime
    buffer_before: timedelta = timedelta(0)
    buffer_after: timedelta = timedelta(0)


def _expanded_utc(slot: BufferedInterval) -> tuple[datetime, datetime]:
    """Normalize two aware instants; reject unsafe or ambiguous input.

    The expanded interval uses [start - before, end + after). Its right edge is
    exclusive: exactly touching buffered boundaries are not a conflict.
    """
    if type(slot) is not BufferedInterval:
        raise ValueError("expected a reviewed BufferedInterval")
    for label in (slot.clinic_id, slot.professional_id):
        if type(label) is not str or not 1 <= len(label) <= 128 or any(
                not (33 <= ord(ch) <= 126) for ch in label):
            raise ValueError("invalid resource identity")
    if type(slot.begins_at) is not datetime or type(slot.ends_at) is not datetime:
        raise ValueError("start and end must be datetime values")
    if (slot.begins_at.tzinfo is None or slot.ends_at.tzinfo is None
            or slot.begins_at.utcoffset() is None or slot.ends_at.utcoffset() is None):
        raise ValueError("both instants must have a timezone")
    if type(slot.buffer_before) is not timedelta or type(slot.buffer_after) is not timedelta:
        raise ValueError("buffers must be timedeltas")
    if not (timedelta(0) <= slot.buffer_before <= timedelta(days=1)
            and timedelta(0) <= slot.buffer_after <= timedelta(days=1)):
        raise ValueError("buffers must be nonnegative and bounded")
    try:
        start = slot.begins_at.astimezone(timezone.utc)
        end = slot.ends_at.astimezone(timezone.utc)
        if not start < end:
            raise ValueError("interval must have positive duration")
        return start - slot.buffer_before, end + slot.buffer_after
    except OverflowError as exc:
        raise ValueError("expanded interval outside supported datetime range") from exc


def intervals_conflict(left: BufferedInterval, right: BufferedInterval) -> bool:
    """Reference predicate only; a transactional DB exclusion is still needed.

    Fail closed on malformed inputs even when clinic/professional differ.
    Comparison ignores calendar and unit intentionally to prevent double
    booking the same professional across two calendars or units in a clinic.
    """
    a_start, a_end = _expanded_utc(left)
    b_start, b_end = _expanded_utc(right)
    if ((left.clinic_id, left.professional_id)
            != (right.clinic_id, right.professional_id)):
        return False
    return a_start < b_end and b_start < a_end


def validate_candidate(candidate: BufferedInterval) -> None:
    """Reject invalid input even when an occupancy snapshot is empty.

    Validation alone is not authorization, proof of complete occupancy, or a
    durable hold. A provider integration must still enforce transactional rules.
    """
    _expanded_utc(candidate)
