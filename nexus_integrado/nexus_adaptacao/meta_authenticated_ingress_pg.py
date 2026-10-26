"""Unrouted authenticated transport evidence, NOT patient/confirmation authority.

Default off. Reuses the existing raw Meta HMAC/clinic router and AES/HMAC/DBAPI
custody primitives, not Google login authority. No constructor I/O, schema setup,
key discovery, sends or conversation processing. Host provisioning must approve
App Secret custody, independent index/encryption keys, fixed routing revision,
retention/erasure, least-privilege ACLs, TLS and bounded/redacted DB connections.
Only text messages are supported deliberately; no interpretation of their text
as consent, selection, patient identity or confirmation occurs here. A channel
sender is NOT an authenticated clinical patient. No public evidence lookup API.
"""
from dataclasses import dataclass
from datetime import datetime, timedelta
import hmac
import json
import re
import secrets

from .google_operator_login_pg import PostgresOperatorLoginStore
from .integration_envelope import inspect_signed_webhook, _reject_duplicate_json_fields

# Meta's primary Context Object reference documents optional reply from/id:
# https://www.postman.com/meta/whatsapp-business-platform/folder/hysdhqs/context-object
# Forwarded/product contexts and non-text messages remain unsupported.
_PURPOSE = 'meta-authenticated-ingress-v1'
_ID = re.compile(r'[A-Za-z0-9._:+/=-]{5,240}\Z')
_SENDER = re.compile(r'[0-9]{5,20}\Z')
_STAMP = re.compile(r'[0-9]{10,11}\Z')
_COLUMNS = 'ingress_ref,received_at,key_id,nonce,ciphertext'


class IngressUnavailable(RuntimeError):
    """No acknowledged receipt; an uncertain write needs reconciliation, not retry."""


@dataclass(frozen=True, repr=False)
class AuthenticatedIngressReceipt:
    ingress_ref: str
    clinic_id: str
    channel_sender_ref: str
    received_at: datetime
    # These are transport evidence only, never approval/confirmation flags.


def _label(value):
    return (type(value) is str and 1 <= len(value) <= 250
            and all(33 <= ord(c) <= 126 for c in value))


class PostgresAuthenticatedMetaIngress:
    def __init__(self, *, connect, cipher, index_key, app_secret,
                 clinic_phone_ids, routing_revision, clock, enabled=False):
        if (type(app_secret) is not bytes or len(app_secret) < 32
                or app_secret == index_key or type(clinic_phone_ids) is not dict
                or not 1 <= len(clinic_phone_ids) <= 100
                or len(set(clinic_phone_ids.values())) != len(clinic_phone_ids)
                or any(not _label(c) or type(p) is not str
                       or not re.fullmatch(r'[0-9]{5,40}', p)
                       for c, p in clinic_phone_ids.items())
                or not _label(routing_revision) or not callable(clock)
                or type(enabled) is not bool):
            raise ValueError('Explicit protected ingress configuration required')
        self._store = PostgresOperatorLoginStore(connect, cipher, index_key=index_key)
        self._secret = app_secret
        self._routes = dict(clinic_phone_ids)
        self._revision = routing_revision
        self._clock, self._enabled = clock, enabled

    def __repr__(self):
        return 'PostgresAuthenticatedMetaIngress(<protected transport custody>)'

    def _message(self, raw, signature):
        verified = inspect_signed_webhook(raw, signature, app_secret=self._secret,
                                          clinic_phone_ids=self._routes)
        payload = json.loads(raw, object_pairs_hook=_reject_duplicate_json_fields)
        if len(payload['entry']) != 1 or len(payload['entry'][0]['changes']) != 1:
            raise ValueError()
        value = payload['entry'][0]['changes'][0]['value']
        messages = value.get('messages')
        if ('statuses' in value or type(messages) is not list or len(messages) != 1
                or verified['item_count'] != 1):
            raise ValueError()
        message = messages[0]
        required = {'id', 'from', 'timestamp', 'type', 'text'}
        if (type(message) is not dict or not required <= set(message)
                or set(message) - required - {'context'}
                or message['type'] != 'text'
                or type(message['text']) is not dict or set(message['text']) != {'body'}
                or type(message['text']['body']) is not str
                or not 1 <= len(message['text']['body']) <= 4096
                or type(message['id']) is not str or not _ID.fullmatch(message['id'])
                or type(message['from']) is not str or not _SENDER.fullmatch(message['from'])
                or type(message['timestamp']) is not str or not _STAMP.fullmatch(message['timestamp'])):
            raise ValueError()
        context = message.get('context')
        if context is not None:
            if (type(context) is not dict or 'id' not in context
                    or set(context) - {'id', 'from'}
                    or type(context['id']) is not str or not _ID.fullmatch(context['id'])
                    or ('from' in context and (type(context['from']) is not str
                        or not _SENDER.fullmatch(context['from'])))):
                raise ValueError()
        elif 'context' in message:
            raise ValueError()
        # Normalize only transport timestamp representation. Text stays EXACT;
        # delivery wrapper metadata, contacts and profile names are not retained.
        return dict(clinic_id=verified['clinic_id'],
                    channel_id=value['metadata']['phone_number_id'],
                    provider_message_id=message['id'], sender=message['from'],
                    event_timestamp=int(message['timestamp']), message_type='text',
                    text=message['text']['body'],
                    reply_context_id=context['id'] if context else None,
                    # Meta context.from describes the quoted message's sender,
                    # NOT the current sender or proof of ownership/confirmation.
                    reply_context_from=context.get('from') if context else None)

    def _read(self, cursor, locator, logical):
        cursor.execute(f'SELECT {_COLUMNS} FROM nexus_meta_ingress_v1.receipts WHERE event_hash=%s',
                       (locator,))
        row = cursor.fetchone()
        if row is None:
            raise ValueError()
        if len(row) != 5 or not _label(row[0]):
            raise ValueError()
        data = self._store._open(_PURPOSE, locator, row[2:])
        if (type(data) is not dict or set(data) != {'schema_version', 'ingress_ref',
                'received_at', 'routing_revision', 'logical', 'fingerprint', 'sender_ref'}
                or type(data['schema_version']) is not int or data['schema_version'] != 1
                or data['ingress_ref'] != row[0] or data['received_at'] != row[1].isoformat()
                or data['logical'] != logical or not _label(data['routing_revision'])):
            raise ValueError()
        fingerprint = self._store._index(_PURPOSE + '-logical', logical).hex()
        sender_ref = self._store._index(_PURPOSE + '-sender',
            [logical['clinic_id'], logical['channel_id'], logical['sender']]).hex()
        if (not hmac.compare_digest(data['fingerprint'], fingerprint)
                or not hmac.compare_digest(data['sender_ref'], sender_ref)):
            raise ValueError()
        return data

    def capture(self, raw, signature):
        """Authenticate bytes, commit evidence, independently read back; never retry.

        Explicit later redelivery may deduplicate the same logical message. It
        does not acknowledge a prior uncertain call or confer patient authority.
        """
        try:
            if not self._enabled:
                raise ValueError()
            logical = self._message(raw, signature)  # verify BEFORE DB or JSON consumers
            store = self._store
            locator = store._index(_PURPOSE + '-event', [logical['clinic_id'],
                logical['channel_id'], logical['provider_message_id']])
            with store._tx() as cursor:
                cursor.execute('SHOW transaction_isolation')
                if cursor.fetchone() != ('read committed',):
                    raise ValueError()
                now = store._now(cursor, self._clock())
                if logical['event_timestamp'] > (now + timedelta(minutes=5)).timestamp():
                    raise ValueError()
                data = dict(schema_version=1, ingress_ref=secrets.token_urlsafe(32),
                    received_at=now.isoformat(), routing_revision=self._revision,
                    logical=logical,
                    fingerprint=store._index(_PURPOSE + '-logical', logical).hex(),
                    sender_ref=store._index(_PURPOSE + '-sender', [logical['clinic_id'],
                        logical['channel_id'], logical['sender']]).hex())
                envelope = store._seal(_PURPOSE, locator, data)
                cursor.execute('''INSERT INTO nexus_meta_ingress_v1.receipts
                    (event_hash,ingress_ref,received_at,key_id,nonce,ciphertext)
                    VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT (event_hash) DO NOTHING''',
                    (locator, data['ingress_ref'], now, *envelope))
                # Separate READ COMMITTED statement sees a concurrently committed
                # winner after ON CONFLICT waits. DB behavior needs real PG proof.
                committed = self._read(cursor, locator, logical)
                finished = store._now(cursor, now)
                if datetime.fromisoformat(committed['received_at']) > finished:
                    raise ValueError()
            with store._tx() as cursor:
                readback = self._read(cursor, locator, logical)
                store._now(cursor, finished)
                if readback != committed:
                    raise ValueError()
            return AuthenticatedIngressReceipt(readback['ingress_ref'], logical['clinic_id'],
                readback['sender_ref'], datetime.fromisoformat(readback['received_at']))
        except Exception:
            raise IngressUnavailable('Ingress unavailable; reconcile uncertain receipt') from None
