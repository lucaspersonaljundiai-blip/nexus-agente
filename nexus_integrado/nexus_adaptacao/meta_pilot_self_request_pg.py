"""Default-off FICTIONAL self-CREATE request custody; no clinical identity.

Provisional TEST protocol, pending Trinity review before any activation:
exact signed text 'NEXUS TESTE AGENDAR PARA MIM', with no reply context.
This is not a production conversation rule or clinical/contact consent. It
creates only an unverified prospective identity for this request; never looks
up existing patients, sets preferences, offers appointments or authorizes WRITE.
No route, migration, send or constructor I/O. Host must approve fictional pilot
participants, retention/replay tombstones, key custody, ACLs and bounded PG
connections separately. The existing ingress supplies authentication, not a DTO
or arbitrary callback. The underlying custody helper supplies crypto, not login.
"""
from dataclasses import dataclass
from datetime import datetime
import secrets

from .meta_authenticated_ingress_pg import PostgresAuthenticatedMetaIngress, _PURPOSE as _INGRESS_PURPOSE

_START = 'NEXUS TESTE AGENDAR PARA MIM'
_PROTOCOL = 'nexus-fictional-self-create-start-v1'
_PURPOSE = 'meta-fictional-self-create-request-v1'


class PilotRequestUnavailable(RuntimeError):
    pass


@dataclass(frozen=True, repr=False)
class FictionalSelfRequest:
    request_ref: str
    patient_ref: str
    clinic_id: str
    channel_ref: str
    contact_ref: str
    ingress_ref: str
    created_at: datetime
    patient_state: str = 'unverified_prospective'
    acting_for: str = 'self'
    operation: str = 'create'


def _opaque(value):
    return (type(value) is str and 1 <= len(value) <= 250
            and all(33 <= ord(c) <= 126 for c in value))


class PostgresFictionalSelfRequestStore:
    def __init__(self, *, ingress, enabled=False, fictional_pilot=False):
        if (type(ingress) is not PostgresAuthenticatedMetaIngress
                or type(enabled) is not bool or type(fictional_pilot) is not bool):
            raise ValueError('Explicit fictional ingress custody required')
        self._ingress = ingress
        self._store = ingress._store
        self._enabled, self._pilot = enabled, fictional_pilot

    def __repr__(self):
        return 'PostgresFictionalSelfRequestStore(<fictional custody, no patient authority>)'

    def _load(self, cursor, event_hash, locator, binding):
        cursor.execute('''SELECT request_ref,patient_ref,created_at,key_id,nonce,ciphertext
            FROM nexus_meta_pilot_requests_v1.requests WHERE origin_event_hash=%s''', (event_hash,))
        row = cursor.fetchone()
        if row is None or len(row) != 6:
            raise ValueError()
        data = self._store._open(_PURPOSE, locator, row[3:])
        if (type(data) is not dict or set(data) != set(binding) | {
                'request_ref', 'patient_ref', 'created_at'}
                or type(data['schema_version']) is not int
                or any(data[k] != v for k, v in binding.items())
                or (data['request_ref'], data['patient_ref']) != row[:2]
                or data['created_at'] != row[2].isoformat()
                or any(not _opaque(data[k]) for k in ('request_ref', 'patient_ref'))
                or len({data[k] for k in ('request_ref', 'patient_ref', 'contact_ref',
                                         'channel_ref', 'ingress_ref')}) != 5):
            raise ValueError()
        return data

    def start(self, raw, signature):
        """Exact technical self-request only; independently verify stored origin.

        Unknown commit is unavailable, without retry. Explicit redelivery of the
        SAME signed provider message returns the same IDs. A different signed
        message is a new request, not authorization for any previous booking.
        """
        try:
            ingress, store = self._ingress, self._store
            if not self._enabled or not self._pilot or ingress._enabled is not True:
                raise ValueError()
            # Real verifier directly, before storage: invalid/ambiguous starts
            # cannot produce a request, nor store unrelated text through this API.
            logical = ingress._message(raw, signature)
            if (logical['text'] != _START or logical['reply_context_id'] is not None
                    or logical['reply_context_from'] is not None):
                raise ValueError()
            receipt = ingress.capture(raw, signature)
            event_hash = store._index(_INGRESS_PURPOSE + '-event', [logical['clinic_id'],
                logical['channel_id'], logical['provider_message_id']])
            with store._tx() as cursor:
                cursor.execute('SHOW transaction_isolation')
                if cursor.fetchone() != ('read committed',):
                    raise ValueError()
                now = store._now(cursor, ingress._clock())
                # Independent actual ciphertext lookup. A fabricated receipt
                # object or valid signature without durable ingress is not enough.
                origin = ingress._read(cursor, event_hash, logical)
                if (origin['ingress_ref'] != receipt.ingress_ref
                        or origin['sender_ref'] != receipt.channel_sender_ref
                        or logical['clinic_id'] != receipt.clinic_id
                        or origin['received_at'] != receipt.received_at.isoformat()
                        or datetime.fromisoformat(origin['received_at']) > now):
                    raise ValueError()
                binding = dict(schema_version=1, protocol_version=_PROTOCOL,
                    clinic_id=logical['clinic_id'],
                    channel_ref=store._index(_PURPOSE + '-channel',
                        [logical['clinic_id'], logical['channel_id']]).hex(),
                    contact_ref=origin['sender_ref'], ingress_ref=origin['ingress_ref'],
                    ingress_fingerprint=origin['fingerprint'],
                    ingress_received_at=origin['received_at'],
                    ingress_routing_revision=origin['routing_revision'],
                    patient_state='unverified_prospective', acting_for='self', operation='create')
                locator = store._index(_PURPOSE, [binding['clinic_id'], binding['ingress_ref']])
                data = dict(binding, request_ref=secrets.token_urlsafe(32),
                    patient_ref=secrets.token_urlsafe(32), created_at=now.isoformat())
                if (any(not _opaque(data[k]) for k in ('request_ref', 'patient_ref'))
                        or len({data[k] for k in ('request_ref', 'patient_ref', 'contact_ref',
                                                 'channel_ref', 'ingress_ref')}) != 5):
                    raise ValueError()
                envelope = store._seal(_PURPOSE, locator, data)
                cursor.execute('''INSERT INTO nexus_meta_pilot_requests_v1.requests
                    (origin_event_hash,request_ref,patient_ref,created_at,key_id,nonce,ciphertext)
                    VALUES (%s,%s,%s,%s,%s,%s,%s)
                    ON CONFLICT (origin_event_hash) DO NOTHING''',
                    (event_hash, data['request_ref'], data['patient_ref'], now, *envelope))
                committed = self._load(cursor, event_hash, locator, binding)
                completed = store._now(cursor, now)
                if not datetime.fromisoformat(origin['received_at']) <= datetime.fromisoformat(
                        committed['created_at']) <= completed:
                    raise ValueError()
            with store._tx() as cursor:
                # Recheck actual ingress too; no trust in request IDs or DTO alone.
                if ingress._read(cursor, event_hash, logical) != origin:
                    raise ValueError()
                readback = self._load(cursor, event_hash, locator, binding)
                store._now(cursor, completed)
                if readback != committed:
                    raise ValueError()
            return FictionalSelfRequest(*(readback[k] for k in ('request_ref', 'patient_ref',
                'clinic_id', 'channel_ref', 'contact_ref', 'ingress_ref')),
                datetime.fromisoformat(readback['created_at']))
        except Exception:
            raise PilotRequestUnavailable('Pilot request unavailable; reconcile uncertain write') from None
