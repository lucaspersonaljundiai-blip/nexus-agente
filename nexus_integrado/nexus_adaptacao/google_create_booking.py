"""Default-off CREATE composition; no writer, credential issuer or durable journal.

PR64/65 dependencies are explicit and absent from the base tree. Imports fail
closed. The owner must implement the exact-confirmation/claim protocol below;
Trinity's booking/slot-only PostgreSQL store does NOT satisfy that protocol.
Initial/reconciliation GETs require freshly checked claim and WRITE authority;
revocation prevents further provider reads and retains an unknown outcome. These
checks are snapshots, not an atomic lease against concurrent revocation.
"""
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Protocol
from .google_oauth_readonly_preflight import is_calendar_scope_profile

from .google_operator_availability import GoogleOperatorAvailability
from .google_oauth_operator_session import GoogleOAuthOperatorSessionResolver
from .google_operator_calendar_reader import _aware
from .rules import available_options


class CreateUnavailable(PermissionError):
    pass


@dataclass(frozen=True, repr=False)
class ConfirmedCreate:
    """Immutable lookup result, not evidence that confirmation actually occurred.

    Only an authenticated owner repository may produce this envelope. Its claim
    MUST compare every field against durable explicit confirmation and preserve
    the exact envelope through finalization/recovery. Never construct from JSON.
    intent is the exact frozen PR64 WriteIntent, with operation=create.
    """
    intent: object
    operator_id: str
    patient_ref: str
    google_account: str
    service_id: str
    slot_id: str
    time_zone: str
    schedule_version: str
    confirmation_ref: str
    idempotency_key: str


@dataclass(frozen=True, repr=False)
class CurrentCreateAuthorization:
    """Trusted verifier result, NOT a consent issuer or a readonly upgrade.

    Verifier must independently authenticate the write credential, current human
    consent and clinic policy, binding account, subject and all intent scope.
    credential_ref and consent_ref identify durable verified evidence, not client
    claims. No existing readonly vault/credential is accepted by this adapter.
    """
    grant: object = field(repr=False)
    operator_id: str
    google_account: str
    policy_version: str
    credential_ref: str
    consent_ref: str
    valid_until: object
    write_authorized: bool = False
    explicit_write_consent: bool = False
    paused: bool = True
    revoked: bool = True


class ConfirmedCreateOwner(Protocol):
    def claim_confirmed(self, command: ConfirmedCreate) -> bool:
        """Atomically compare durable explicit confirmation + ALL command fields,
        claim stable operation/idempotency identity and acquire service-buffered
        interval exclusion. Reject changed/replayed/unknown/in-flight attempts.
        Retain exclusion through provider outcome and durable finalization.
        """
    def still_claimed(self, command: ConfirmedCreate) -> bool:
        """Fresh exact claim/confirmation/lease check; no state synthesis."""
    def finalize_confirmed(self, command, state, event_id) -> bool:
        """Commit exact intent-correlated result; retain unknown claims for
        reconciliation-only recovery, never release for another POST attempt.
        """


def _label(value):
    return (type(value) is str and 1 <= len(value) <= 250
            and all(33 <= ord(c) <= 126 for c in value))


class GoogleCreateBooking:
    def __init__(self, *, availability, resolve_operator, verify_write_authorization,
                 owner, transport, clock, enabled=False):
        if (type(availability) is not GoogleOperatorAvailability
                or type(resolve_operator) is not GoogleOAuthOperatorSessionResolver
                or availability._resolve is not resolve_operator
                or type(enabled) is not bool
                or any(not callable(d) for d in (verify_write_authorization, transport,
                    clock, getattr(owner, 'claim_confirmed', None),
                    getattr(owner, 'still_claimed', None),
                    getattr(owner, 'finalize_confirmed', None)))):
            raise ValueError('Explicit trusted create dependencies required')
        self._availability, self._resolve = availability, resolve_operator
        self._verify, self._owner = verify_write_authorization, owner
        self._transport, self._clock, self._enabled = transport, clock, enabled

    def create(self, environ, command):
        """Return ONLY the owner-coordinated outcome, never transport success.

        No replay recovery is attempted here. Unknown outcomes belong to the
        existing owner's reconciliation workflow, which must not call create.
        """
        if not self._enabled:
            raise CreateUnavailable('Authorized create unavailable')
        try:
            from .calendar_write_candidate import (
                CalendarWriteCandidate, TestCalendarGrant, WriteIntent, WRITE_SCOPE,
            )
            from trinity_booking_boundary import coordinate_booking
            from trinity_calendar_adapter import CandidateWriterAdapter
            if type(command) is not ConfirmedCreate or type(command.intent) is not WriteIntent:
                raise ValueError()
            i = command.intent
            if (i.operation != 'create' or i.expected_etag is not None
                    or any(not _label(v) for v in (command.operator_id,
                        command.patient_ref, command.google_account, command.service_id,
                        command.slot_id, command.time_zone,
                        command.schedule_version, command.confirmation_ref,
                        command.idempotency_key))):
                raise ValueError()
            # Validate actual zone, not an arbitrary timezone label. UTC instants
            # remain in WriteIntent and are compared exactly by the owner.
            from zoneinfo import ZoneInfo
            ZoneInfo(command.time_zone)
            context = self._resolve(environ)
            if (context.operator_id, context.clinic_id, context.calendar_id,
                    context.expected_google_account) != (
                    command.operator_id, i.clinic_id, i.calendar_id, command.google_account):
                raise ValueError()
            started = _aware(self._clock())

            def authorization():
                current = self._resolve(environ)
                if current != context:
                    raise ValueError()
                a = self._verify(current, command)
                now = _aware(self._clock())
                if (type(a) is not CurrentCreateAuthorization
                        or type(a.grant) is not TestCalendarGrant
                        or a.write_authorized is not True or a.explicit_write_consent is not True
                        or a.paused is not False or a.revoked is not False
                        or (a.operator_id, a.google_account) != (
                            context.operator_id, context.expected_google_account)
                        or any(not _label(v) for v in (a.policy_version,
                            a.credential_ref, a.consent_ref))
                        or now < started or now >= _aware(a.valid_until)
                        or now >= context.expires_at
                        or not is_calendar_scope_profile(a.grant.scopes,write=True) or a.grant.enabled is not True
                        or (a.grant.clinic_id, a.grant.calendar_id,
                            a.grant.professional_id, a.grant.unit_id) != (
                            i.clinic_id, i.calendar_id, i.professional_id, i.unit_id)
                        or now + timedelta(seconds=30) >= _aware(a.grant.expires_at)):
                    raise ValueError()
                return a

            initial = authorization()

            def unchanged_authorization():
                current = authorization()
                # PR64 deliberately excludes token from grant equality/repr.
                return current == initial and current.grant.token == initial.grant.token

            def bound_schedule():
                policy = self._availability._policy(context)
                schedule = self._availability._schedule(context, policy)
                if (schedule.request.patient_token != command.patient_ref
                        or schedule.service.service_id != command.service_id
                        or policy.calendar_timezone != command.time_zone
                        or schedule.schedule_version != command.schedule_version):
                    raise ValueError()
                return policy, schedule

            def guard(intent):
                if intent != i or self._owner.still_claimed(command) is not True:
                    return False
                if not unchanged_authorization():
                    return False
                # Runs after candidate GET and immediately before mutation;
                # existing availability checks service buffers + config + read
                # policy/session freshness. Never accepts an old offered slot.
                before_schedule = bound_schedule()
                result = self._availability.query(environ)
                if bound_schedule() != before_schedule:
                    return False
                if (result.schedule_version != command.schedule_version
                        or not any((o.slot_id, o.professional_id, o.unit_id,
                                    o.begins_at, o.ends_at) == (
                                    command.slot_id, i.professional_id, i.unit_id,
                                    i.start, i.end) for o in result.options)):
                    return False
                if not unchanged_authorization():
                    return False
                if self._owner.still_claimed(command) is not True:
                    return False
                # Bound blocking owner/verifier I/O; no clock rollback or stale
                # availability can silently survive a slow final claim check.
                final_schedule = bound_schedule()
                if final_schedule != before_schedule:
                    return False
                policy, schedule = final_schedule
                now = _aware(self._clock())
                if not (result.checked_at <= now <= result.checked_at + timedelta(seconds=5)
                        and now < _aware(initial.valid_until)
                        and now < _aware(policy.valid_until)
                        and now < _aware(schedule.valid_until)
                        and now + timedelta(seconds=30) < _aware(initial.grant.expires_at)
                        and now < context.expires_at):
                    return False
                # Reuse the original rules at the final clock so even a short
                # owner/verifier wait cannot cross minimum-notice eligibility.
                # Google blockers were checked above; this is not a second
                # provider snapshot or a claim of atomicity with outside edits.
                selected = tuple(s for s in schedule.slots if s.slot_id == command.slot_id)
                return bool(available_options(schedule.request, schedule.service,
                    {schedule.practitioner.professional_id: schedule.practitioner},
                    selected, schedule.local_appointments, now=now))

            def current_transport(request):
                if request.method == 'GET':
                    # Initial GET follows the potentially blocking durable claim;
                    # fallback GET may follow an uncertain POST. Neither may use
                    # authority merely captured before those operations.
                    # Current authorization is the LAST blocking lookup before
                    # GET; owner lookup cannot subsequently hide a revocation.
                    if (self._owner.still_claimed(command) is not True
                            or not unchanged_authorization()):
                        raise PermissionError('Current CREATE read unavailable')
                    now = _aware(self._clock())
                    if (now < started or now >= _aware(initial.valid_until)
                            or now >= context.expires_at
                            or now + timedelta(seconds=30) >= _aware(initial.grant.expires_at)):
                        raise PermissionError('Current CREATE read unavailable')
                elif request.method != 'POST':
                    raise PermissionError('CREATE transport operation unavailable')
                # No new blocking check on POST after the reviewed prewrite
                # availability/notice guard. GET denial becomes candidate's
                # unknown transport outcome; coordinator retains recovery work.
                return self._transport(request)

            candidate = CalendarWriteCandidate(initial.grant, transport=current_transport,
                clock=self._clock, prewrite_check=guard)
            # Candidate validation before durable claim or any provider I/O.
            candidate._validate(i)

            owner = self._owner
            class Store:
                def claim(self, booking_id, slot_key):
                    return (booking_id == i.booking_id and slot_key == command.idempotency_key
                            and owner.claim_confirmed(command) is True)

                def finalize(self, booking_id, state, event_id):
                    return (booking_id == i.booking_id
                            and owner.finalize_confirmed(command, state, event_id) is True)

            return coordinate_booking(i.booking_id, command.idempotency_key,
                Store(), CandidateWriterAdapter(candidate, i))
        except Exception:
            # Fixed failure without credentials, patient refs or provider details.
            # Any claimed-but-unfinalized operation remains owner's recovery job.
            raise CreateUnavailable('Authorized create unavailable') from None
