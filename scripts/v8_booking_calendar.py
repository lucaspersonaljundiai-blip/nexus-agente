"""Native V8 readback and separately authorized booking changes.

The read capability may use the existing events-scoped credential for GET.
It is never accepted as a mutation capability. PATCH/DELETE additionally need
an exact native intent permit, fresh signed admission and the shared calendar
lock. No adapter changes the V6 policy, reopens CREATE or retries uncertainty.
"""
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import re

from nexus_integrado.nexus_adaptacao.calendar_write_candidate import (
    CalendarWriteCandidate, HttpRequest, TestCalendarGrant, WriteIntent, _ETAG,
)
from .v8_booking_origin import BookingOrigin
from .v8_booking_changes import (
    CalendarObservation, ChangeIntent, ChangeOutcome, CurrentBooking, PROTECTED_SESSION,
)
from .v8_session_briefing import BookingPosition, BriefingReadback
from .v8_native_calendar_transport import V8GoogleChangeHTTPSClient, V8GoogleReadHTTPSClient


_HEX = re.compile(r'[0-9a-f]{64}\Z')


def utcnow():
    return datetime.now(timezone.utc)


@dataclass(frozen=True)
class NativeReadCapability:
    grant: TestCalendarGrant = field(repr=False)
    current: object = field(repr=False, compare=False)


@dataclass(frozen=True)
class NativeMutationCapability:
    """Only the trusted native policy factory constructs this capability.

    The old V6 create/cancel/reschedule flags cannot produce it. It is bound
    to one newly confirmed operation and cannot be inferred from BOOKED alone.
    """
    origin_sha256: str
    intent_sha256: str
    kind: str
    grant: TestCalendarGrant = field(repr=False)
    not_after: datetime
    current: object = field(repr=False, compare=False)


def _binding(origin):
    return {name: getattr(origin, name) for name in (
        'clinic_id', 'calendar_id', 'professional_id', 'unit_id')}


def _grant_matches(origin, grant, now):
    return (type(origin) is BookingOrigin and type(grant) is TestCalendarGrant
            and grant.enabled is True and type(now) is datetime and now.tzinfo is not None
            and grant.expires_at.tzinfo is not None and now < grant.expires_at
            and all(getattr(grant, name) == value for name, value in _binding(origin).items()))


def _original_intent(origin):
    return WriteIntent(origin.clinic_id, origin.calendar_id, origin.professional_id,
        origin.unit_id, origin.booking_id, origin.operation_ref, 'create',
        origin.starts_at, origin.ends_at)


def _event_matches(origin, event, *, starts_at, ends_at, fingerprint, etag=None):
    """Exact single fictional event, owned by the original booking identity."""
    try:
        original = _original_intent(origin)
        private = event['extendedProperties']['private']
        start, end = event['start'], event['end']
        return (type(event) is dict and original.event_id == origin.event_id == event.get('id')
            and type(private) is dict and private.get('nexusOwner') == original.owner
            and private.get('nexusIntent') == fingerprint
            and type(fingerprint) is str and _HEX.fullmatch(fingerprint) is not None
            and type(event.get('etag')) is str and _ETAG.fullmatch(event['etag']) is not None
            and (etag is None or event['etag'] == etag)
            and event.get('status') == 'confirmed' and event.get('summary') == 'NEXUS - TESTE FICTICIO'
            and event.get('transparency', 'opaque') == 'opaque'
            and event.get('eventType', 'default') == 'default'
            and not any(event.get(name) for name in (
                'attendees', 'attendeesOmitted', 'recurrence', 'recurringEventId',
                'originalStartTime', 'endTimeUnspecified'))
            and type(start) is dict and type(end) is dict
            and 'date' not in start and 'date' not in end
            and datetime.fromisoformat(start['dateTime'].replace('Z', '+00:00')) == starts_at
            and datetime.fromisoformat(end['dateTime'].replace('Z', '+00:00')) == ends_at)
    except Exception:
        return False


class NativeBookingCalendar:
    def __init__(self, *, read_access=None, mutation_access=None, availability=None,
                 resource_lock=None, clock=utcnow, enabled=False, open_request=None):
        if (type(enabled) is not bool or not callable(clock)
                or any(value is not None and not callable(value) for value in
                       (read_access, mutation_access, availability, resource_lock, open_request))):
            raise ValueError('Trusted native Calendar dependencies required')
        self.read_access, self.mutation_access, self.available = read_access, mutation_access, availability
        self.resource_lock, self.clock, self.enabled, self.opener = resource_lock, clock, enabled, open_request

    def _read(self, origin, *, revision, starts_at, ends_at, etag=None, fingerprint=None):
        if not self.enabled or self.read_access is None or type(origin) is not BookingOrigin:
            return None
        try:
            if type(revision) is not int or revision < 0:
                return None
            original = _original_intent(origin)
            if origin.event_id != original.event_id:
                return None
            if revision == 0:
                if (starts_at, ends_at) != (origin.starts_at, origin.ends_at):
                    return None
                fingerprint = original.fingerprint
            elif type(fingerprint) is not str or not _HEX.fullmatch(fingerprint):
                return None
            access = self.read_access(origin)
            if (type(access) is not NativeReadCapability or not callable(access.current)
                    or not _grant_matches(origin, access.grant, self.clock())
                    or access.current() is not True):
                return None
            client = V8GoogleReadHTTPSClient(grant=access.grant, event_id=origin.event_id,
                current_authority=access.current, clock=self.clock, enabled=True, open_request=self.opener)
            from urllib.parse import quote
            url = ('https://www.googleapis.com/calendar/v3/calendars/'
                   + quote(origin.calendar_id, safe='') + '/events/' + origin.event_id)
            response = client(HttpRequest('GET', url, {
                'Authorization': 'Bearer ' + access.grant.token, 'Accept': 'application/json'},
                timeout_seconds=8))
            observed = self.clock()
            if (response.status != 200 or access.current() is not True
                    or not _grant_matches(origin, access.grant, self.clock())
                    or not timedelta(0) <= self.clock() - observed < timedelta(seconds=5)
                    or not _event_matches(origin, response.body, starts_at=starts_at, ends_at=ends_at,
                                          fingerprint=fingerprint, etag=etag)):
                return None
            return CalendarObservation(origin.origin_sha256, origin.calendar_id, origin.event_id,
                response.body['etag'], starts_at, ends_at, observed, True, fingerprint)
        except Exception:
            return None

    def read_current(self, origin, current=None):
        if type(origin) is not BookingOrigin:
            return None
        if current is None:
            return self._read(origin, revision=0, starts_at=origin.starts_at, ends_at=origin.ends_at)
        if (type(current) is not CurrentBooking or current.origin_sha256 != origin.origin_sha256
                or current.session_id != origin.session_id or current.booking_id != origin.booking_id
                or (current.calendar_id, current.event_id) != (origin.calendar_id, origin.event_id)
                or current.active is not True or current.pending_change is not False):
            return None
        return self._read(origin, revision=current.revision, starts_at=current.starts_at,
            ends_at=current.ends_at, etag=current.etag, fingerprint=current.provider_intent_sha256)

    def briefing_readback(self, origin, position):
        if (type(position) is not BookingPosition or position.origin_sha256 != origin.origin_sha256
                or position.active is not True or position.pending_change is not False):
            return None
        proof = self._read(origin, revision=position.booking_revision, starts_at=position.starts_at,
            ends_at=position.ends_at, etag=position.etag,
            fingerprint=getattr(position, 'provider_intent_sha256', None))
        return (BriefingReadback(origin.origin_sha256, position.booking_revision, proof.calendar_id,
            proof.event_id, origin.booking_id, proof.starts_at, proof.ends_at, proof.observed_at,
            True, proof.etag) if proof else None)

    def availability(self, origin, current=None):
        if not self.enabled or not callable(self.available):
            return ()
        try:
            return tuple(self.available(origin, current, None))
        except Exception:
            return ()

    def _intent(self, origin, intent, *, require_current=True):
        if (type(origin) is not BookingOrigin or type(intent) is not ChangeIntent
                or origin.session_id == PROTECTED_SESSION
                or (intent.session_id, intent.origin_sha256, intent.booking_id, intent.event_id)
                   != (origin.session_id, origin.origin_sha256, origin.booking_id, origin.event_id)
                or any(getattr(intent, name) != value for name, value in _binding(origin).items())
                or intent.kind not in ('CANCEL', 'RESCHEDULE')
                or type(intent.intent_sha256) is not str or not _HEX.fullmatch(intent.intent_sha256)
                or require_current and self.clock() >= intent.expires_at):
            return None
        start, end = ((intent.old_starts_at, intent.old_ends_at) if intent.kind == 'CANCEL' else
                      (intent.target_starts_at, intent.target_ends_at))
        value = WriteIntent(origin.clinic_id, origin.calendar_id, origin.professional_id,
            origin.unit_id, origin.booking_id, 'v8change-' + intent.intent_sha256[:48],
            'cancel' if intent.kind == 'CANCEL' else 'reschedule', start, end, intent.expected_etag)
        if value.event_id != origin.event_id:
            return None
        return value

    def execute_change(self, origin, intent, *, admission):
        if (not self.enabled or not callable(self.mutation_access)
                or not callable(self.resource_lock) or not callable(admission)):
            return ChangeOutcome('REJECTED')
        try:
            provider_intent = self._intent(origin, intent)
            if provider_intent is None:
                return ChangeOutcome('REJECTED')
            with self.resource_lock(_binding(origin)) as acquired:
                if acquired is not True:
                    return ChangeOutcome('REJECTED')
                capability = self.mutation_access(origin, intent)
                if type(capability) is not NativeMutationCapability:
                    return ChangeOutcome('REJECTED')
                def current():
                    return ((capability.origin_sha256, capability.intent_sha256, capability.kind)
                            == (origin.origin_sha256, intent.intent_sha256, intent.kind)
                        and _grant_matches(origin, capability.grant, self.clock())
                        and self.clock() < min(capability.not_after, intent.expires_at)
                        and callable(capability.current) and capability.current() is True)
                if current() is not True or admission(intent) is not True:
                    return ChangeOutcome('REJECTED')
                available_at = self.clock()
                if intent.kind == 'RESCHEDULE':
                    if not callable(self.available):
                        return ChangeOutcome('REJECTED')
                    allowed = self.available(origin, None, (provider_intent.start, provider_intent.end))
                    if allowed is not True:
                        return ChangeOutcome('CONFLICT')
                    available_at = self.clock()
                client = V8GoogleChangeHTTPSClient(grant=capability.grant, intent=provider_intent,
                    current_authority=current, clock=self.clock, enabled=True, open_request=self.opener)
                last = {}
                def transport(request):
                    if request.method in ('PATCH', 'DELETE'):
                        last['mutation_attempted'] = True
                    response = client(request)
                    last.update(final_response=response, final_at=self.clock())
                    if request.method == 'GET':
                        last.update(response=response, observed_at=self.clock())
                    return response
                def prewrite(value):
                    response = last.get('response')
                    expected_fingerprint = intent.expected_provider_fingerprint
                    if intent.booking_revision == 0:
                        expected_fingerprint = _original_intent(origin).fingerprint
                    return (value == provider_intent and response is not None and response.status == 200
                        and current() and admission(intent) is True
                        and timedelta(0) <= self.clock()-last['observed_at'] < timedelta(seconds=5)
                        and timedelta(0) <= self.clock()-available_at < timedelta(seconds=30)
                        and _event_matches(origin, response.body, starts_at=intent.old_starts_at,
                            ends_at=intent.old_ends_at, fingerprint=expected_fingerprint, etag=intent.expected_etag))
                candidate = CalendarWriteCandidate(capability.grant, transport=transport,
                    clock=self.clock, prewrite_check=prewrite)
                result = candidate.attempt(provider_intent)
                state = {'applied':'APPLIED','conflict':'CONFLICT','rejected':'REJECTED'}.get(result.state,'UNKNOWN')
                if last.get('mutation_attempted') and (admission(intent) is not True or current() is not True
                        or intent.kind == 'CANCEL' and last.get('final_response') is not None
                        and last['final_response'].status in (404, 410)):
                    state = 'UNKNOWN'
                if state == 'APPLIED' and intent.kind == 'RESCHEDULE':
                    response = last.get('final_response')
                    if (response is None or response.status not in (200, 201)
                            or not _event_matches(origin, response.body, starts_at=provider_intent.start,
                                ends_at=provider_intent.end, fingerprint=provider_intent.fingerprint,
                                etag=result.etag)):
                        state = 'UNKNOWN'
                return ChangeOutcome(state, result.event_id, result.etag,
                    provider_intent.start if intent.kind == 'RESCHEDULE' else None,
                    provider_intent.end if intent.kind == 'RESCHEDULE' else None,
                    intent.intent_sha256, last.get('final_at', self.clock()),
                    provider_intent.fingerprint if state == 'APPLIED' and intent.kind == 'RESCHEDULE' else None)
        except Exception:
            return ChangeOutcome('UNKNOWN')

    def reconcile_change(self, origin, intent):
        """GET only. A deleted/missing event never proves which DELETE won."""
        if not self.enabled or not callable(self.read_access):
            return ChangeOutcome('UNKNOWN')
        try:
            provider_intent = self._intent(origin, intent, require_current=False)
            if provider_intent is None or intent.kind == 'CANCEL':
                return ChangeOutcome('UNKNOWN')
            access = self.read_access(origin)
            if (type(access) is not NativeReadCapability or not callable(access.current)
                    or not _grant_matches(origin, access.grant, self.clock()) or access.current() is not True):
                return ChangeOutcome('UNKNOWN')
            client = V8GoogleReadHTTPSClient(grant=access.grant, event_id=origin.event_id,
                current_authority=access.current, clock=self.clock, enabled=True, open_request=self.opener)
            last = {}
            def read_only(request):
                if request.method != 'GET':
                    raise PermissionError('Reconciliation is read only')
                response = client(request)
                last.update(response=response, observed_at=self.clock())
                return response
            candidate = CalendarWriteCandidate(access.grant, transport=read_only, clock=self.clock,
                prewrite_check=lambda _: False)
            result = candidate.reconcile(provider_intent)
            if (result.state != 'applied' or access.current() is not True
                    or not _grant_matches(origin, access.grant, self.clock())
                    or 'response' not in last or last['response'].status != 200
                    or not timedelta(0) <= self.clock()-last['observed_at'] < timedelta(seconds=5)
                    or not _event_matches(origin, last['response'].body, starts_at=provider_intent.start,
                        ends_at=provider_intent.end, fingerprint=provider_intent.fingerprint, etag=result.etag)):
                return ChangeOutcome('UNKNOWN')
            return ChangeOutcome('APPLIED', result.event_id, result.etag, provider_intent.start,
                provider_intent.end, intent.intent_sha256, last['observed_at'], provider_intent.fingerprint)
        except Exception:
            return ChangeOutcome('UNKNOWN')
