"""Unwired, pure shape validation for ChangeStore v2 operation evidence.

No authority, hashing, SQL, provider call or durable result is produced here.
Digests MUST come from the reviewed upstream protocol. A coherent fabricated
snapshot passes shape validation; the transactional owner must authenticate it,
bind scope/intent, compare the locked source row and read shared occupancy.
"""
from dataclasses import dataclass, fields
from datetime import datetime, timedelta, timezone
import re


_DIGEST = re.compile(r"[0-9a-f]{64}\Z")
_MAX_REVISION = 9223372036854775807


def _label(value):
    if (type(value) is not str or not 1 <= len(value) <= 250
            or any(not 33 <= ord(c) <= 126 for c in value)):
        raise ValueError("Invalid evidence label")


def _digest(value):
    if type(value) is not str or not _DIGEST.fullmatch(value):
        raise ValueError("Invalid evidence digest")


def _instant(value):
    try:
        if type(value) is not datetime or value.tzinfo is None or value.utcoffset() is None:
            raise ValueError
        return value.astimezone(timezone.utc)
    except (ValueError, TypeError, OverflowError):
        raise ValueError("Invalid evidence instant") from None


@dataclass(frozen=True)
class OccupancyEvidenceV2:
    starts: datetime
    ends: datetime
    service_id: str
    buffer_before_seconds: int
    buffer_after_seconds: int
    buffer_policy_revision: str
    buffer_policy_digest: str
    occupancy_digest: str

    def __post_init__(self):
        start, end = _instant(self.starts), _instant(self.ends)
        if not timedelta(0) < end - start <= timedelta(days=1):
            raise ValueError("Invalid evidence interval")
        for value in (self.buffer_before_seconds, self.buffer_after_seconds):
            if type(value) is not int or not 0 <= value <= 86400:
                raise ValueError("Invalid evidence buffer")
        _label(self.service_id)
        _label(self.buffer_policy_revision)
        _digest(self.buffer_policy_digest)
        _digest(self.occupancy_digest)
        try:
            start - timedelta(seconds=self.buffer_before_seconds)
            end + timedelta(seconds=self.buffer_after_seconds)
        except OverflowError:
            raise ValueError("Evidence occupancy exceeds datetime range") from None
        object.__setattr__(self, "starts", start)
        object.__setattr__(self, "ends", end)


@dataclass(frozen=True)
class ChangeEvidenceV2:
    operation: str
    source_booking_revision: int
    source: OccupancyEvidenceV2
    target: OccupancyEvidenceV2 | None
    confirmation_reference: str
    confirmation_digest: str
    occupancy_fingerprint: str

    def __post_init__(self):
        if type(self.operation) is not str or self.operation not in ("cancel", "reschedule"):
            raise ValueError("Invalid evidence operation")
        if (type(self.source_booking_revision) is not int
                or not 0 <= self.source_booking_revision < _MAX_REVISION):
            raise ValueError("Invalid source revision")
        if type(self.source) is not OccupancyEvidenceV2:
            raise ValueError("Complete source evidence required")
        if ((self.operation == "cancel" and self.target is not None)
                or (self.operation == "reschedule" and type(self.target) is not OccupancyEvidenceV2)):
            raise ValueError("Operation target mismatch")
        _label(self.confirmation_reference)
        _digest(self.confirmation_digest)
        _digest(self.occupancy_fingerprint)

    def operation_columns(self):
        """Fresh parameter mapping; not an INSERT, claim or authorization.

        Includes the 19 additive columns and existing operation/starts/ends.
        Scope, booking, operation_id, legacy fingerprint and state intentionally
        remain the future transactional owner's responsibility.
        """
        interval = self.target if self.operation == "reschedule" else self.source
        result = {
            "occupancy_version": 2, "operation": self.operation,
            "starts": interval.starts, "ends": interval.ends,
            "source_booking_revision": self.source_booking_revision,
            "confirmation_reference": self.confirmation_reference,
            "confirmation_digest": self.confirmation_digest,
            "occupancy_fingerprint": self.occupancy_fingerprint,
        }
        for field in fields(OccupancyEvidenceV2):
            result["source_" + field.name] = getattr(self.source, field.name)
            if field.name not in ("starts", "ends"):
                result["target_" + field.name] = (
                    getattr(self.target, field.name) if self.target is not None else None
                )
        return result
