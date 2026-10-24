"""Read-only adapter over the EXISTING local-pilot DurableAgenda state row.

Not a new business store or PostgreSQL durability proof. The host must explicitly
choose this configured SQLite source as authoritative for its pilot, provide a
fresh read-only connection and independently resolve the operator's authorized
request. No connection factory, schema, patient, request or permission is created.
Never call DurableAgenda.open/lock: even its read path updates the state row.
"""
from dataclasses import dataclass
from datetime import datetime, timedelta
from hashlib import sha256
import json
import math

from .durable_agenda import DurableAgenda, _FIELDS, _TYPES, _load
from .google_gate import CalendarScope
from .google_oauth_backend_http import OperatorContext
from .google_operator_availability import OperatorScheduleSnapshot
from .google_operator_calendar_reader import CurrentCalendarReadPolicy, _aware
from .google_readonly import CalendarReadOnlyError
from .rules import Appointment, OfferRequest, Practitioner, ServiceProfile, Slot
from .workflow import Booking, ClientPreference


@dataclass(frozen=True, repr=False)
class AuthenticatedScheduleRequest:
    """Current trusted request-repository record, NEVER parsed from HTTP input.

    The repository owns operator-to-patient/service authorization and consent.
    Its fixed expiry and revision must change when that decision changes.
    """
    context: OperatorContext
    request: OfferRequest
    revision: str
    period_start: datetime
    period_end: datetime
    valid_until: datetime


def _unique_object(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError()
        value[key] = item
    return value


def _validate_encoding(node, *, depth=0):
    if depth > 32:
        raise ValueError()
    if type(node) in (str, bool, int, float) or node is None:
        if type(node) is float and not math.isfinite(node):
            raise ValueError()
        return
    if type(node) is not dict:
        raise ValueError()
    tag = node.get('type')
    if tag == 'datetime':
        if set(node) != {'type', 'value'} or type(node['value']) is not str:
            raise ValueError()
        return
    if tag in ('dict', 'frozenset', 'set', 'tuple', 'list'):
        if set(node) != {'type', 'items'} or type(node['items']) is not list:
            raise ValueError()
        items = node['items']
        if tag == 'dict':
            seen = set()
            for pair in items:
                if (type(pair) is not list or len(pair) != 2
                        or type(pair[0]) is not str or pair[0] in seen):
                    raise ValueError()
                seen.add(pair[0])
                _validate_encoding(pair[1], depth=depth + 1)
        else:
            for item in items:
                _validate_encoding(item, depth=depth + 1)
        return
    if tag not in _TYPES or set(node) != {'type', 'fields'}:
        raise ValueError()
    fields = node['fields']
    if type(fields) is not dict or set(fields) != set(_TYPES[tag].__dataclass_fields__):
        raise ValueError()
    for item in fields.values():
        _validate_encoding(item, depth=depth + 1)


class DurableAgendaScheduleSource:
    """Callable load_schedule(context, policy), off by default and SELECT-only.

    mappings is trusted server configuration: {(clinic_id, calendar_id): scope}.
    connect() must return a fresh SQLite-compatible connection already configured
    query_only; this adapter verifies that guard but does not configure it.
    request_resolver(context, policy) must read current authorization, not a cache.
    """
    def __init__(self, *, connect, mappings, request_resolver, clock, enabled=False):
        if (any(not callable(dep) for dep in (connect, request_resolver, clock))
                or type(mappings) is not dict or not 1 <= len(mappings) <= 100
                or type(enabled) is not bool):
            raise ValueError('Explicit configured schedule dependencies required')
        self._mappings = dict(mappings)
        pairs = set()
        for key, scope in self._mappings.items():
            if (type(key) is not tuple or len(key) != 2
                    or any(type(v) is not str or not 1 <= len(v) <= 250
                           or any(ord(c) < 33 or ord(c) > 126 for c in v) for v in key)
                    or type(scope) is not CalendarScope or key[1] != scope.calendar_id
                    or (key[0], scope.professional_id, scope.unit_id) in pairs):
                raise ValueError('Invalid server schedule mapping')
            pairs.add((key[0], scope.professional_id, scope.unit_id))
        self._connect, self._request, self._clock = connect, request_resolver, clock
        self._enabled = enabled

    def __repr__(self):
        return 'DurableAgendaScheduleSource(<configured local-pilot dependencies>)'

    def __call__(self, context, policy):
        try:
            if not self._enabled:
                raise ValueError()
            before = _aware(self._clock())
            if (type(context) is not OperatorContext
                    or type(policy) is not CurrentCalendarReadPolicy
                    or (policy.operator_id, policy.clinic_id, policy.scope.calendar_id,
                        policy.google_account) != (context.operator_id, context.clinic_id,
                        context.calendar_id, context.expected_google_account)
                    or policy.read_authorized is not True or policy.clinic_consented is not True
                    or policy.paused is not False or policy.revoked is not False
                    or self._mappings.get((context.clinic_id, context.calendar_id)) != policy.scope
                    or before >= context.expires_at or before >= _aware(policy.valid_until)):
                raise ValueError()
            selection = self._request(context, policy)
            if (type(selection) is not AuthenticatedScheduleRequest
                    or selection.context != context or type(selection.request) is not OfferRequest
                    or type(selection.request.contact_authorized) is not bool
                    or type(selection.request.first_visit) is not bool
                    or type(selection.revision) is not str or not 1 <= len(selection.revision) <= 128
                    or any(ord(c) < 33 or ord(c) > 126 for c in selection.revision)
                    or before >= _aware(selection.valid_until)
                    or not _aware(selection.period_start) < _aware(selection.period_end)
                    or selection.period_end <= before
                    or selection.period_end - selection.period_start > timedelta(days=46)):
                raise ValueError()
            connection = self._connect()
            try:
                guard = connection.execute('PRAGMA query_only').fetchone()
                if (getattr(connection, 'in_transaction', None) is not False
                        or type(guard) not in (tuple, list) or len(guard) != 1
                        or type(guard[0]) is not int or guard[0] != 1):
                    raise ValueError()
                row = connection.execute(
                    'SELECT payload, version FROM agenda_state WHERE clinic_id=?',
                    (context.clinic_id,)).fetchone()
            finally:
                connection.close()
            if (type(row) not in (tuple, list) or len(row) != 2
                    or type(row[1]) is not int or row[1] != 1
                    or type(row[0]) is not str or not 1 <= len(row[0].encode()) <= 2_000_000):
                raise ValueError()
            raw = json.loads(row[0], object_pairs_hook=_unique_object,
                             parse_constant=lambda _: (_ for _ in ()).throw(ValueError()))
            # Do not use the legacy missing-holds fallback in _load: all current
            # occupancy sources must be present, even when explicitly empty.
            if type(raw) is not dict or set(raw) != _FIELDS:
                raise ValueError()
            for encoded in raw.values():
                _validate_encoding(encoded)
            detached = object.__new__(DurableAgenda)  # no open, lock, constructor or I/O
            _load(detached, row[0])
            for name, expected, identifier in (
                    ('services', ServiceProfile, 'service_id'),
                    ('practitioners', Practitioner, 'professional_id'),
                    ('slots', Slot, 'slot_id'), ('patients', ClientPreference, 'patient_token'),
                    ('bookings', Booking, 'booking_id'),
                    ('external_blockers', Appointment, 'appointment_id'),
                    ('internal_holds', Appointment, 'appointment_id')):
                records = getattr(detached, name)
                if (type(records) is not dict or any(type(value) is not expected
                        or key != getattr(value, identifier) for key, value in records.items())):
                    raise ValueError()
            request = selection.request
            # Stored patient preferences remain current consent/service evidence;
            # a separate authenticated selector cannot silently elevate them.
            if detached.patients[request.patient_token].request() != request:
                raise ValueError()
            service = detached.services[request.service_id]
            practitioner = detached.practitioners[policy.scope.professional_id]
            for slot in detached.slots.values():
                if (slot.service_id not in detached.services
                        or slot.professional_id not in detached.practitioners):
                    raise ValueError()
            for booking in detached.bookings.values():
                if booking.status != 'cancelled':
                    # _existing uses the BOOKING service for occupied duration
                    # and buffers. Reuse the domain's relationship checks before
                    # that conversion; a different short service could free a
                    # conflicting slot. Cancelled historical rows stay excluded.
                    detached._validate_booking(booking)
            slots = tuple(sorted((s for s in detached.slots.values()
                if (s.service_id, s.professional_id, s.unit_id) ==
                   (request.service_id, policy.scope.professional_id, policy.scope.unit_id)
                and s.end > selection.period_start and s.start < selection.period_end),
                key=lambda s: (s.start, s.slot_id)))
            appointments = tuple(detached._existing())
            # Include exact bytes AND bound request/configuration. Schema version
            # 1 is not a revision. Fixed deadlines keep repeated reads comparable.
            identity = json.dumps([row[0], context.clinic_id, context.calendar_id,
                policy.scope.professional_id, policy.scope.unit_id,
                policy.permission_version, selection.revision,
                request.patient_token, request.service_id,
                selection.period_start.isoformat(), selection.period_end.isoformat(),
                selection.valid_until.isoformat()], separators=(',', ':'))
            version = sha256(identity.encode()).hexdigest()
            now = _aware(self._clock())
            valid_until = min(context.expires_at, policy.valid_until, selection.valid_until)
            if now < before or now >= valid_until or selection.period_end <= now:
                raise ValueError()
            return OperatorScheduleSnapshot(context.clinic_id, policy.scope,
                policy.permission_version, version, valid_until,
                selection.period_start, selection.period_end, service, practitioner,
                slots, appointments, request)
        except Exception:
            raise CalendarReadOnlyError('Configured schedule unavailable') from None
