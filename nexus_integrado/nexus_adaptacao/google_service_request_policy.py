"""Prepared fictional request -> configured service bridge, default off.

NOT clinical eligibility, patient identity, slot availability, consent, a booking
or WRITE authorization. Routing narrows a signed request; actual current scoped
DB delegation plus protected approved policy supplies read authority. No new
ledger, preferences or invented operator session. All stores share custody and
actual DB principal is checked on each independent request read.

Selection may ALREADY BE PERSISTED when later delegation/configuration fails.
These phases are not an atomic transaction; no automatic retries/compensation.
Returned snapshot is not a lease. Actual grants, policies, approved fictional
protocol/participants and PostgreSQL/ACL validation remain prerequisites.
"""
from dataclasses import dataclass, field, replace
from datetime import datetime
import hmac
from types import MethodType

from .meta_authenticated_ingress_pg import _PURPOSE as _INGRESS
from .meta_pilot_service_selection_pg import (
    PostgresFictionalServiceSelectionStore, _GRAMMAR, _PROTOCOL,
)
from .google_service_approved_config_pg import GoogleServiceApprovedConfigReader
from .google_approved_service_config_pg import ApprovedServiceConfig
from .google_service_delegation_pg import _principal, _PRINCIPAL, _SCOPE, _aware, _label


@dataclass(frozen=True)
class ServiceRequestPolicyRoute:
    sponsor_operator_id: str
    calendar_id: str
    google_account: str
    professional_id: str
    unit_id: str
    credential_ref: str


@dataclass(frozen=True, repr=False)
class ConfiguredFictionalServiceRequest:
    request_ref: str
    patient_ref: str
    clinic_id: str
    channel_ref: str
    contact_ref: str
    selection_ref: str
    selection_revision: int
    approved_config: ApprovedServiceConfig
    checked_at: datetime
    patient_state: str = field(default='unverified_prospective', init=False)
    configured_service: bool = field(default=True, init=False)
    clinical_eligibility_established: bool = field(default=False, init=False)
    availability_checked: bool = field(default=False, init=False)
    booking_performed: bool = field(default=False, init=False)
    requires_fresh_revalidation: bool = field(default=True, init=False)


class ConfiguredServiceUnavailable(PermissionError):
    pass


def _same_callable(a, b):
    return a is b or (type(a) is MethodType and type(b) is MethodType
                     and a.__self__ is b.__self__ and a.__func__ is b.__func__)


class GoogleServiceRequestPolicyReader:
    def __init__(self, *, selections, configurations, routing, enabled=False):
        if (type(selections) is not PostgresFictionalServiceSelectionStore
                or type(configurations) is not GoogleServiceApprovedConfigReader
                or type(routing) is not dict or not 1 <= len(routing) <= 100
                or type(enabled) is not bool):
            raise ValueError('Explicit configured request dependencies required')
        left, right = selections._store, configurations._store
        if (not _same_callable(left._connect, right._connect)
                or left._cipher is not right._cipher
                or not hmac.compare_digest(left._index_key, right._index_key)
                or not _same_callable(selections._ingress._clock, configurations._clock)):
            raise ValueError('Shared protected custody required')
        for key, route in routing.items():
            if (type(key) is not tuple or len(key) != 2 or any(not _label(v) for v in key)
                    or type(route) is not ServiceRequestPolicyRoute
                    or any(not _label(getattr(route, name)) for name in route.__dataclass_fields__)
                    or len(route.credential_ref) != 64
                    or any(c not in '0123456789abcdef' for c in route.credential_ref)):
                raise ValueError('Invalid trusted routing')
        self._selection, self._config = selections, configurations
        self._routing, self._enabled = dict(routing), enabled
        self._delegation = configurations._reader
        self._store, self._clock = left, configurations._clock

    def _current_selection(self, logical, authority, minimum):
        store, selections, reader = self._store, self._selection, self._delegation
        match = _GRAMMAR.fullmatch(logical['text'])
        if match is None or logical['reply_context_id'] is not None or logical['reply_context_from'] is not None:
            raise ValueError()
        service_id, request_ref = match.groups()
        principal = {k: getattr(authority, k) for k in _PRINCIPAL}
        grant_binding = principal | {k: getattr(authority, k) for k in _SCOPE}
        event_hash = store._index(_INGRESS + '-event', [logical['clinic_id'],
            logical['channel_id'], logical['provider_message_id']])
        with store._tx() as cursor:
            cursor.execute('SHOW transaction_isolation')
            if cursor.fetchone() != ('read committed',) or _principal(cursor) != principal:
                raise ValueError()
            current, now = reader._grant(cursor, grant_binding, minimum)
            if current != authority:
                raise ValueError()
            origin = selections._origin(cursor, event_hash)
            if origin['logical'] != logical:
                raise ValueError()
            request = selections._request(cursor, request_ref, origin, now)
            binding = dict(schema_version=1, protocol_version=_PROTOCOL,
                request_ref=request_ref, patient_ref=request['patient_ref'],
                clinic_id=request['clinic_id'], channel_ref=request['channel_ref'],
                contact_ref=request['contact_ref'], request_ingress_ref=request['ingress_ref'],
                ingress_ref=origin['ingress_ref'], ingress_fingerprint=origin['fingerprint'],
                ingress_received_at=origin['received_at'], requested_service_id=service_id,
                service_validation='unvalidated')
            selection = selections._selection(cursor, event_hash, binding)
            head = selections._head(cursor, request_ref)
            if (selection is None or head != (selection['revision'], selection['selection_ref'])
                    or (request['clinic_id'], service_id) != (authority.clinic_id, authority.service_id)):
                raise ValueError()
            current, now = reader._grant(cursor, grant_binding, now)
            if current != authority or _principal(cursor) != principal:
                raise ValueError()
            finished = reader._now(cursor, now, authority.valid_until)
            if not datetime.fromisoformat(origin['received_at']) <= datetime.fromisoformat(selection['created_at']) <= finished:
                raise ValueError()
        final = _aware(self._clock())
        if not finished <= final < authority.valid_until:
            raise ValueError()
        return (origin, request, selection), final

    def _gates_enabled(self):
        selections = self._selection
        return all(flag is True for flag in (self._enabled, selections._enabled, selections._pilot,
            selections._requests._enabled, selections._requests._pilot, selections._ingress._enabled,
            self._config._enabled, self._delegation._enabled))

    def resolve(self, raw, signature):
        return self._resolve(raw, signature, expected=None)

    def revalidate(self, raw, signature, *, expected):
        """Read-only authenticated revalidation; expected pins, never authority.

        No capture/select/INSERT. Actual raw HMAC, protected origin/request/head,
        DB principal/delegation and approved policy are checked independently.
        """
        if type(expected) is not ConfiguredFictionalServiceRequest:
            raise ConfiguredServiceUnavailable('Current configured fictional service unavailable') from None
        return self._resolve(raw, signature, expected=expected)

    def _resolve(self, raw, signature, *, expected):
        try:
            selections, config, reader = self._selection, self._config, self._delegation
            if not self._gates_enabled():
                raise ValueError()
            started = _aware(self._clock())
            receipt = selections.select(raw, signature) if expected is None else None
            if expected is not None and started < _aware(expected.checked_at):
                raise ValueError()
            logical = selections._ingress._message(raw, signature)
            match = _GRAMMAR.fullmatch(logical['text'])
            if match is None or (receipt is not None and not receipt.is_current):
                raise ValueError()
            service_id, request_ref = match.groups()
            route = self._routing[(logical['clinic_id'], service_id)]
            scope = dict(clinic_id=logical['clinic_id'], service_id=service_id,
                **{k: getattr(route, k) for k in route.__dataclass_fields__})
            authority = reader.read(**scope, purpose='calendar_read')
            first, checked = self._current_selection(logical, authority, started)
            if (first[1]['request_ref'] != request_ref or (receipt is not None and
                    (first[2]['selection_ref'] != receipt.selection_ref
                     or first[2]['revision'] != receipt.selection_revision))):
                raise ValueError()
            if expected is None:
                policy = config.discover_current(**scope)
            else:
                policy = config.load_pinned(**scope,
                    expected_source_ref=expected.approved_config.source_ref,
                    expected_revision=expected.approved_config.revision,
                    expected_config_digest=expected.approved_config.config_digest)
            if reader.read(**scope, purpose='calendar_read') != authority:
                raise ValueError()
            second, checked = self._current_selection(logical, authority, checked)
            if second != first:
                raise ValueError()
            pinned = config.load_pinned(**scope, expected_source_ref=policy.source_ref,
                expected_revision=policy.revision, expected_config_digest=policy.config_digest)
            if pinned != policy or reader.read(**scope, purpose='calendar_read') != authority:
                raise ValueError()
            last, checked = self._current_selection(logical, authority, checked)
            if last != first or not policy.content.effective_from <= checked < policy.content.valid_until:
                raise ValueError()
            request, selection = last[1], last[2]
            result = ConfiguredFictionalServiceRequest(request['request_ref'], request['patient_ref'],
                request['clinic_id'], request['channel_ref'], request['contact_ref'],
                selection['selection_ref'], selection['revision'], policy, checked)
            if not self._gates_enabled():
                raise ValueError()
            if expected is not None and replace(result, checked_at=expected.checked_at) != expected:
                raise ValueError()
            return result
        except Exception:
            raise ConfiguredServiceUnavailable('Current configured fictional service unavailable') from None
