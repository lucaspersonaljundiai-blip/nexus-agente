"""Opt-in, read-only availability composition over existing eligibility rules.

No route, credentials, persistence, provider transport or booking implementation.
The host must provide an authoritative clinic-bound schedule repository: existing
business objects have no clinic field and cannot establish that binding alone.
"""
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from .google_gate import CalendarScope
from .google_oauth_operator_session import GoogleOAuthOperatorSessionResolver
from .google_operator_calendar_reader import (
    CurrentCalendarReadPolicy, GoogleOperatorCalendarReader, _aware,
)
from .google_readonly import CalendarReadOnlyError
from .rules import (
    Appointment, OfferRequest, Practitioner, ServiceProfile, Slot, available_options,
)


@dataclass(frozen=True, repr=False)
class OperatorScheduleSnapshot:
    """Trusted repository envelope, never request JSON or an authority issuer.

    The repository owns the clinic binding of ALL nested objects, including
    cross-professional local appointments needed for patient/resource conflicts.
    Every change must advance schedule_version. The request/contact authorization
    is host-owned too; no patient information is returned from this module.
    """
    clinic_id: str
    scope: CalendarScope
    permission_version: str
    schedule_version: str
    valid_until: datetime
    period_start: datetime
    period_end: datetime
    service: ServiceProfile
    practitioner: Practitioner
    slots: tuple[Slot, ...]
    local_appointments: tuple[Appointment, ...]
    request: OfferRequest

    def __repr__(self):
        return 'OperatorScheduleSnapshot(<trusted clinic-bound repository record>)'


@dataclass(frozen=True)
class AvailabilityOption:
    slot_id: str
    professional_id: str
    unit_id: str
    begins_at: datetime
    ends_at: datetime


@dataclass(frozen=True)
class OperatorAvailability:
    options: tuple[AvailabilityOption, ...]
    checked_at: datetime
    schedule_version: str
    offerings_not_bookings: bool = field(default=True, init=False)
    reservation_stored: bool = field(default=False, init=False)
    booking_performed: bool = field(default=False, init=False)
    requires_fresh_read_before_confirmation: bool = field(default=True, init=False)


class GoogleOperatorAvailability:
    """Delegate eligibility unchanged; discard results on authority/data changes.

    Read/schedule rechecks are not an atomic lease. Results remain provisional;
    selection, explicit confirmation, revalidation and booking are separate.
    """
    def __init__(self, *, reader, resolve_operator, load_read_policy,
                 load_schedule, clock, enabled=False):
        if (type(reader) is not GoogleOperatorCalendarReader
                or type(resolve_operator) is not GoogleOAuthOperatorSessionResolver
                or any(not callable(dep) for dep in
                       (load_read_policy, load_schedule, clock))
                or type(enabled) is not bool):
            raise ValueError('Explicit trusted availability dependencies required')
        self._reader, self._resolve = reader, resolve_operator
        self._policy, self._schedule = load_read_policy, load_schedule
        self._clock, self._enabled = clock, enabled

    def query(self, environ):
        """No caller-supplied clinic, scope, slot, patient or permission IDs."""
        try:
            if not self._enabled:
                raise ValueError()
            started = _aware(self._clock())
            context = self._resolve(environ)
            policy = self._policy(context)

            def check_policy(current, now):
                if (type(current) is not CurrentCalendarReadPolicy
                        or type(current.scope) is not CalendarScope
                        or current.read_authorized is not True
                        or current.clinic_consented is not True
                        or current.paused is not False or current.revoked is not False
                        or (current.operator_id, current.clinic_id,
                            current.scope.calendar_id, current.google_account) !=
                           (context.operator_id, context.clinic_id,
                            context.calendar_id, context.expected_google_account)
                        or now >= _aware(current.valid_until)
                        or now >= context.expires_at):
                    raise ValueError()

            before_schedule = _aware(self._clock())
            if before_schedule < started:
                raise ValueError()
            check_policy(policy, before_schedule)
            schedule = self._schedule(context, policy)

            def check_schedule(current, now):
                if (type(current) is not OperatorScheduleSnapshot
                        or current.clinic_id != context.clinic_id
                        or current.scope != policy.scope
                        or current.permission_version != policy.permission_version
                        or type(current.schedule_version) is not str
                        or not 1 <= len(current.schedule_version) <= 128
                        or any(ord(c) < 33 or ord(c) > 126 for c in current.schedule_version)
                        or now >= _aware(current.valid_until)
                        or not _aware(current.period_start) < _aware(current.period_end)
                        or current.period_end <= now
                        or current.period_end - current.period_start > timedelta(days=46)
                        or type(current.service) is not ServiceProfile
                        or type(current.practitioner) is not Practitioner
                        or type(current.request) is not OfferRequest
                        or current.request.service_id != current.service.service_id
                        or current.practitioner.professional_id != policy.scope.professional_id
                        or type(current.slots) is not tuple
                        or type(current.local_appointments) is not tuple
                        or any(type(s) is not Slot for s in current.slots)
                        or any(type(a) is not Appointment for a in current.local_appointments)):
                    raise ValueError()
                # Frozen business objects must also have immutable collections;
                # otherwise an in-place mutation could evade the final equality.
                collections = (current.service.required_resources,
                    current.practitioner.specialties, current.practitioner.permitted_service_ids,
                    current.request.allowed_professional_ids, current.request.allowed_unit_ids,
                    *(s.resource_ids for s in current.slots),
                    *(a.resource_ids for a in current.local_appointments))
                if any(type(value) is not frozenset for value in collections):
                    raise ValueError()
                if len({s.slot_id for s in current.slots}) != len(current.slots):
                    raise ValueError()
                for slot in current.slots:
                    if (slot.service_id, slot.professional_id, slot.unit_id) != (
                            current.service.service_id, policy.scope.professional_id,
                            policy.scope.unit_id):
                        raise ValueError()
                    protected_start = slot.start - timedelta(minutes=current.service.buffer_before_minutes)
                    protected_end = slot.start + timedelta(minutes=(current.service.duration_minutes
                                                                   + current.service.buffer_after_minutes))
                    if not current.period_start <= protected_start < protected_end <= current.period_end:
                        raise ValueError()

            before_read = _aware(self._clock())
            if before_read < before_schedule:
                raise ValueError()
            check_policy(policy, before_read)
            check_schedule(schedule, before_read)
            snapshot = self._reader.read(environ, period_start=schedule.period_start,
                                         period_end=schedule.period_end)
            now = _aware(self._clock())
            if now < before_read:
                raise ValueError()
            snapshot.require_fresh(now=now, max_age=timedelta(minutes=2))
            if (snapshot.calendar_id, snapshot.professional_id, snapshot.unit_id) != (
                    policy.scope.calendar_id, policy.scope.professional_id, policy.scope.unit_id):
                raise ValueError()
            for slot in schedule.slots:
                if not snapshot.covers(
                    slot.start - timedelta(minutes=schedule.service.buffer_before_minutes),
                    slot.start + timedelta(minutes=(schedule.service.duration_minutes
                                                    + schedule.service.buffer_after_minutes))):
                    raise ValueError()
            accepted = available_options(schedule.request, schedule.service,
                {schedule.practitioner.professional_id: schedule.practitioner}, schedule.slots,
                (*schedule.local_appointments, *snapshot.blockers), now=now)
            current_context = self._resolve(environ)
            current_policy = self._policy(current_context)
            if current_context != context or current_policy != policy:
                raise ValueError()
            current_schedule = self._schedule(current_context, current_policy)
            # Schedule lookup itself may span a revocation or session change.
            final_context = self._resolve(environ)
            final_policy = self._policy(final_context)
            completed = _aware(self._clock())
            if (completed < now or current_schedule != schedule
                    or final_context != context or final_policy != policy):
                raise ValueError()
            check_policy(final_policy, completed)
            check_schedule(current_schedule, completed)
            snapshot.require_fresh(now=completed, max_age=timedelta(minutes=2))
            # Re-evaluate at completion so an elapsed minimum-notice boundary
            # cannot turn a previously eligible slot into a stale offer.
            accepted = available_options(schedule.request, schedule.service,
                {schedule.practitioner.professional_id: schedule.practitioner}, accepted,
                (*schedule.local_appointments, *snapshot.blockers), now=completed)
            return OperatorAvailability(tuple(AvailabilityOption(
                s.slot_id, s.professional_id, s.unit_id, s.start,
                s.start + timedelta(minutes=schedule.service.duration_minutes))
                for s in accepted), completed, schedule.schedule_version)
        except Exception:
            raise CalendarReadOnlyError('Authorized availability unavailable') from None
