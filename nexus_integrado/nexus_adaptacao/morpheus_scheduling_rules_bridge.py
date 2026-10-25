"""Unwired pure conversion; supplied pins are labels, never authentication.

The host must load/revalidate a protected approved revision and bind ALL supplied
values to it. This module neither loads that source nor creates a request/offer.
"""
from dataclasses import dataclass
from datetime import datetime, timezone
import re

from .google_approved_scheduling_content import scheduling_data
from .morpheus_service_rules_bridge import service_profile_from_explicit_fields
from .rules import Practitioner, ServiceProfile, Slot


@dataclass(frozen=True)
class SchedulingSourcePin:
    clinic_id: str
    calendar_id: str
    service_id: str
    professional_id: str
    unit_id: str
    source_ref: str
    revision: int
    config_digest: str

    def __post_init__(self):
        labels = (self.clinic_id, self.calendar_id, self.service_id,
                  self.professional_id, self.unit_id, self.source_ref)
        if any(type(v) is not str or not 1 <= len(v) <= 250
               or any(not 33 <= ord(c) <= 126 for c in v) for v in labels):
            raise ValueError("Invalid scheduling source scope")
        if self.calendar_id.lower() in ("primary", "default", "personal", "principal"):
            raise ValueError("Explicit calendar required")
        if type(self.revision) is not int or self.revision <= 0:
            raise ValueError("Invalid scheduling source revision")
        if type(self.config_digest) is not str or not re.fullmatch(r"[0-9a-f]{64}", self.config_digest):
            raise ValueError("Invalid scheduling source digest")


@dataclass(frozen=True)
class SchedulingRuleInputs:
    pin: SchedulingSourcePin
    service: ServiceProfile
    practitioner: Practitioner
    candidates: tuple[Slot, ...]
    period_start: datetime
    period_end: datetime


def adapt_scheduling_content(content, *, pin, duration_minutes,
                             buffer_before_seconds, buffer_after_seconds):
    """Convert the complete validated source atomically in memory, without IO.

    Candidates retain capacity ends/status/resources. Empty collections remain
    explicit values; no missing collection defaults to empty. source_version is
    the supplied config digest, NOT a Google ETag or proof of current authority.
    No patient preferences, conflicts, consent or availability are invented.
    """
    try:
        if type(pin) is not SchedulingSourcePin:
            raise ValueError()
        # Frozen DTOs are not a security boundary; revalidate pin shape on use.
        SchedulingSourcePin(**vars(pin))
        scheduling_data(content, duration_minutes=duration_minutes,
                        buffer_before_seconds=buffer_before_seconds,
                        buffer_after_seconds=buffer_after_seconds)
        service = service_profile_from_explicit_fields(
            service_id=pin.service_id, specialty=content.specialty,
            duration_minutes=duration_minutes, buffer_before_seconds=buffer_before_seconds,
            buffer_after_seconds=buffer_after_seconds, required_resources=content.required_resources,
            minimum_notice_minutes=content.minimum_notice_minutes,
            first_visit_allowed=content.first_visit_allowed,
            requires_human_approval=content.requires_human_approval)
        practitioner = Practitioner(pin.professional_id, content.practitioner_specialties,
            content.practitioner_permitted_service_ids, content.practitioner_active)
        candidates = tuple(Slot(row.slot_id, pin.service_id, pin.professional_id, pin.unit_id,
            row.start.astimezone(timezone.utc), row.end.astimezone(timezone.utc),
            row.resource_ids, row.status, pin.config_digest) for row in content.candidates)
        return SchedulingRuleInputs(pin, service, practitioner, candidates,
            content.period_start.astimezone(timezone.utc), content.period_end.astimezone(timezone.utc))
    except (ValueError, TypeError, AttributeError, OverflowError):
        raise ValueError("Scheduling source cannot be represented safely") from None
