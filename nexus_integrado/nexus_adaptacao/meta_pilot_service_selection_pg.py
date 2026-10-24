"""Unrouted fictional service-selection INTENT; never approved eligibility.

Provisional TEST grammar pending Trinity review before activation:
NEXUS TESTE SERVICO <service_id> PEDIDO <request_ref>
Exact case/spacing, no reply context. Service ID is UNVALIDATED preference: no
service existence, configuration approval, scheduling or offer is inferred.
Protected request and both ingress records are verified independently using
existing AES/HMAC custody. No raw original webhook must be retained for lookup.
No patient registry, SQLite preferences, messages, bookings or Google WRITE.
"""
from dataclasses import dataclass
from datetime import datetime
import re
import secrets

from .meta_authenticated_ingress_pg import _PURPOSE as _INGRESS
from .meta_pilot_self_request_pg import (
    PostgresFictionalSelfRequestStore, _PURPOSE as _REQUEST,
    _PROTOCOL as _START_PROTOCOL, _START, _opaque,
)

_PURPOSE = 'meta-fictional-service-selection-v1'
_PROTOCOL = 'nexus-fictional-service-selection-v1'
_GRAMMAR = re.compile(r'NEXUS TESTE SERVICO ([!-~]{1,250}) PEDIDO ([!-~]{1,250})\Z')


class ServiceSelectionUnavailable(RuntimeError):
    pass


@dataclass(frozen=True, repr=False)
class FictionalServiceSelection:
    selection_ref: str
    request_ref: str
    requested_service_id: str
    selection_revision: int
    current_revision: int
    is_current: bool
    service_validation: str = 'unvalidated'


class PostgresFictionalServiceSelectionStore:
    def __init__(self, *, requests, enabled=False, fictional_pilot=False):
        if (type(requests) is not PostgresFictionalSelfRequestStore
                or type(enabled) is not bool or type(fictional_pilot) is not bool):
            raise ValueError('Explicit fictional request custody required')
        self._requests = requests
        self._ingress, self._store = requests._ingress, requests._store
        self._enabled, self._pilot = enabled, fictional_pilot

    def _origin(self, cursor, event_hash):
        store, ingress = self._store, self._ingress
        cursor.execute('''SELECT ingress_ref,received_at,key_id,nonce,ciphertext
            FROM nexus_meta_ingress_v1.receipts WHERE event_hash=%s''', (event_hash,))
        row = cursor.fetchone()
        if row is None or len(row) != 5:
            raise ValueError()
        opened = store._open(_INGRESS, event_hash, row[2:])
        logical = opened['logical']
        # AAD alone binds ciphertext to the database key. Reconstruct the key
        # from the protected identity too, rather than trusting stored metadata.
        expected_hash = store._index(_INGRESS + '-event', [logical['clinic_id'],
            logical['channel_id'], logical['provider_message_id']])
        if expected_hash != event_hash:
            raise ValueError()
        validated = ingress._read(cursor, event_hash, logical)
        if validated != opened or ingress._routes.get(logical['clinic_id']) != logical['channel_id']:
            raise ValueError()
        return validated

    def _request(self, cursor, request_ref, new_origin, now):
        store = self._store
        # ALL selection writers serialize on this already committed request row.
        cursor.execute('''SELECT origin_event_hash FROM nexus_meta_pilot_requests_v1.requests
            WHERE request_ref=%s FOR UPDATE''', (request_ref,))
        row = cursor.fetchone()
        if row is None or len(row) != 1:
            raise ValueError()
        origin = self._origin(cursor, bytes(row[0]))
        logical = origin['logical']
        if (logical['message_type'] != 'text' or logical['text'] != _START
                or logical['reply_context_id'] is not None or logical['reply_context_from'] is not None
                or (logical['clinic_id'], logical['channel_id'], origin['sender_ref']) !=
                   (new_origin['logical']['clinic_id'], new_origin['logical']['channel_id'],
                    new_origin['sender_ref'])):
            raise ValueError()
        binding = dict(schema_version=1, protocol_version=_START_PROTOCOL,
            clinic_id=logical['clinic_id'],
            channel_ref=store._index(_REQUEST + '-channel',
                [logical['clinic_id'], logical['channel_id']]).hex(),
            contact_ref=origin['sender_ref'], ingress_ref=origin['ingress_ref'],
            ingress_fingerprint=origin['fingerprint'], ingress_received_at=origin['received_at'],
            ingress_routing_revision=origin['routing_revision'],
            patient_state='unverified_prospective', acting_for='self', operation='create')
        locator = store._index(_REQUEST, [binding['clinic_id'], binding['ingress_ref']])
        request = self._requests._load(cursor, bytes(row[0]), locator, binding)
        if (request['request_ref'] != request_ref
                or not datetime.fromisoformat(origin['received_at']) <= datetime.fromisoformat(
                    request['created_at']) <= now):
            raise ValueError()
        return request

    def _selection(self, cursor, event_hash, binding):
        cursor.execute('''SELECT selection_ref,request_ref,revision,created_at,key_id,nonce,ciphertext
            FROM nexus_meta_pilot_selections_v1.selections WHERE origin_event_hash=%s''', (event_hash,))
        row = cursor.fetchone()
        if row is None:
            return None
        if len(row) != 7 or type(row[2]) is not int or row[2] <= 0:
            raise ValueError()
        data = self._store._open(_PURPOSE, event_hash, row[4:])
        if (type(data) is not dict or set(data) != set(binding) | {'selection_ref', 'revision', 'created_at'}
                or type(data['schema_version']) is not int or type(data['revision']) is not int
                or any(data[k] != v for k, v in binding.items())
                or (data['selection_ref'], data['request_ref'], data['revision']) != row[:3]
                or data['created_at'] != row[3].isoformat() or not _opaque(data['selection_ref'])):
            raise ValueError()
        return data

    def _head(self, cursor, request_ref):
        cursor.execute('''SELECT revision,selection_ref FROM nexus_meta_pilot_selections_v1.heads
            WHERE request_ref=%s''', (request_ref,))
        row = cursor.fetchone()
        if row is not None and (len(row) != 2 or type(row[0]) is not int
                                or row[0] <= 0 or not _opaque(row[1])):
            raise ValueError()
        return row

    def select(self, raw, signature):
        """Return original selection plus CURRENT head observed under request lock.

        Old replay never rewinds head. This readback is not a lease: future offer
        construction must independently pin/recheck current_revision and policy.
        """
        try:
            ingress, store = self._ingress, self._store
            if (not self._enabled or not self._pilot or not self._requests._enabled
                    or not self._requests._pilot or ingress._enabled is not True):
                raise ValueError()
            logical = ingress._message(raw, signature)
            match = _GRAMMAR.fullmatch(logical['text'])
            if (match is None or logical['reply_context_id'] is not None
                    or logical['reply_context_from'] is not None):
                raise ValueError()
            service_id, request_ref = match.groups()
            receipt = ingress.capture(raw, signature)
            event_hash = store._index(_INGRESS + '-event', [logical['clinic_id'],
                logical['channel_id'], logical['provider_message_id']])
            with store._tx() as cursor:
                cursor.execute('SHOW transaction_isolation')
                if cursor.fetchone() != ('read committed',):
                    raise ValueError()
                now = store._now(cursor, ingress._clock())
                origin = self._origin(cursor, event_hash)
                if (origin['logical'] != logical or origin['ingress_ref'] != receipt.ingress_ref
                        or datetime.fromisoformat(origin['received_at']) > now):
                    raise ValueError()
                request = self._request(cursor, request_ref, origin, now)
                binding = dict(schema_version=1, protocol_version=_PROTOCOL,
                    request_ref=request_ref, patient_ref=request['patient_ref'],
                    clinic_id=request['clinic_id'], channel_ref=request['channel_ref'],
                    contact_ref=request['contact_ref'], request_ingress_ref=request['ingress_ref'],
                    ingress_ref=origin['ingress_ref'], ingress_fingerprint=origin['fingerprint'],
                    ingress_received_at=origin['received_at'], requested_service_id=service_id,
                    service_validation='unvalidated')
                head = self._head(cursor, request_ref)
                selected = self._selection(cursor, event_hash, binding)
                if selected is None:
                    cursor.execute("SELECT nextval('nexus_meta_pilot_selections_v1.revision_seq')")
                    revision = cursor.fetchone()[0]
                    if type(revision) is not int or revision <= (head[0] if head else 0):
                        raise ValueError()
                    selected = dict(binding, selection_ref=secrets.token_urlsafe(32),
                                    revision=revision, created_at=now.isoformat())
                    if not _opaque(selected['selection_ref']):
                        raise ValueError()
                    envelope = store._seal(_PURPOSE, event_hash, selected)
                    cursor.execute('''INSERT INTO nexus_meta_pilot_selections_v1.selections
                        (origin_event_hash,selection_ref,request_ref,revision,created_at,key_id,nonce,ciphertext)
                        VALUES (%s,%s,%s,%s,%s,%s,%s,%s)''',
                        (event_hash, selected['selection_ref'], request_ref, revision, now, *envelope))
                    if head is None:
                        cursor.execute('''INSERT INTO nexus_meta_pilot_selections_v1.heads
                            (request_ref,revision,selection_ref) VALUES (%s,%s,%s) RETURNING revision''',
                            (request_ref, revision, selected['selection_ref']))
                    else:
                        cursor.execute('''UPDATE nexus_meta_pilot_selections_v1.heads
                            SET revision=%s,selection_ref=%s WHERE request_ref=%s
                            AND revision=%s AND selection_ref=%s RETURNING revision''',
                            (revision, selected['selection_ref'], request_ref, *head))
                    if cursor.fetchone() != (revision,):
                        raise ValueError()
                elif head is None or selected['revision'] > head[0]:
                    raise ValueError()
                completed = store._now(cursor, now)
            with store._tx() as cursor:
                cursor.execute('SHOW transaction_isolation')
                if cursor.fetchone() != ('read committed',):
                    raise ValueError()
                now = store._now(cursor, completed)
                current_origin = self._origin(cursor, event_hash)
                current_request = self._request(cursor, request_ref, current_origin, now)
                readback = self._selection(cursor, event_hash, binding)
                head = self._head(cursor, request_ref)
                if (current_origin != origin or current_request != request or readback != selected
                        or head is None or head[0] < readback['revision']
                        or (head[0] == readback['revision'] and head[1] != readback['selection_ref'])
                        or not datetime.fromisoformat(origin['received_at']) <= datetime.fromisoformat(
                            readback['created_at']) <= now):
                    raise ValueError()
                store._now(cursor, now)
            return FictionalServiceSelection(selected['selection_ref'], request_ref, service_id,
                selected['revision'], head[0], selected['revision'] == head[0])
        except Exception:
            raise ServiceSelectionUnavailable('Service selection unavailable; reconcile uncertain write') from None
