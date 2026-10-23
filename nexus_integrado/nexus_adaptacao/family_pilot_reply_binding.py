"""Review-only persistence of a trusted single-send response; no transport.

Not imported by the sender/runtime. Caller must obtain status/body directly from
its authenticated, no-redirect Meta transport for the stated test-phone request.
Never expose these arguments as an unauthenticated reconciliation HTTP endpoint.
Payload validation cannot establish provider origin. No send, retry, DDL or env.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import re

from .integration_envelope import _reject_duplicate_json_fields
from .family_pilot_receipts import bind_accepted_reply

_PHONE = '1368227223044885'
_RECIPIENT = re.compile(r'[0-9]{10,15}\Z')
_PROVIDER = re.compile(r'wamid\.[A-Za-z0-9._:+/=-]{1,234}\Z')
_DIGEST = re.compile(r'[0-9a-f]{64}\Z')


class ReplyBindingError(RuntimeError):
    """No persistence acknowledgement; never permission to resend."""


def _nonfinite(_):
    raise ValueError('Non-finite JSON forbidden')


def persist_accepted_reply(connection_factory, *, http_status: int,
                           response_body: bytes, clinic_id: str,
                           phone_id: str, recipient: str, event_digest: str,
                           digest_key: bytes) -> dict:
    """Bind provider reference and mark accepted in ONE acknowledged transaction.

    Restricted pilot contract: one digit-only recipient, HTTP 200, one message,
    matching contacts input/wa_id, WhatsApp product, and no error/held response.
    Rejection/unknown outcome must remain non-retriable. Connection factory must
    use psycopg context-manager commit/rollback/close semantics, as for ingress.
    An existing attempted/unknown/accepted event is required; queued is forbidden.
    Existing identical bindings are idempotent. Conflicts roll back both writes.
    """
    if (type(clinic_id) is not str or not 0 < len(clinic_id) <= 200 or
            type(phone_id) is not str or phone_id != _PHONE or
            type(recipient) is not str or not _RECIPIENT.fullmatch(recipient) or
            type(event_digest) is not str or not _DIGEST.fullmatch(event_digest) or
            type(digest_key) is not bytes or len(digest_key) < 32):
        raise ValueError('Invalid trusted reply context')
    try:
        if (type(http_status) is not int or http_status != 200 or
                type(response_body) is not bytes or not 0 < len(response_body) <= 4096):
            raise ValueError()
        payload = json.loads(response_body, object_pairs_hook=_reject_duplicate_json_fields,
                             parse_constant=_nonfinite)
        if (type(payload) is not dict or payload.get('messaging_product') != 'whatsapp' or
                'error' in payload):
            raise ValueError()
        messages, contacts = payload.get('messages'), payload.get('contacts')
        if (type(messages) is not list or len(messages) != 1 or type(messages[0]) is not dict or
                type(contacts) is not list or len(contacts) != 1 or type(contacts[0]) is not dict):
            raise ValueError()
        provider_id = messages[0].get('id')
        if (type(provider_id) is not str or not _PROVIDER.fullmatch(provider_id) or
                contacts[0].get('input') != recipient or contacts[0].get('wa_id') != recipient or
                messages[0].get('message_status', 'accepted') != 'accepted'):
            raise ValueError()
    except (ValueError, TypeError, KeyError, IndexError, UnicodeDecodeError):
        raise ValueError('Reply acceptance not established') from None
    sender_digest = hmac.new(digest_key,
        ('family_contact\0' + clinic_id + '\0' + recipient).encode('utf-8'),
        hashlib.sha256).hexdigest()
    try:
        with connection_factory() as conn:
            if getattr(conn, 'autocommit', None) is not False:
                raise ValueError('Transactional connection required')
            with conn.cursor() as cur:
                # UPDATE locks the matching row until commit in PostgreSQL;
                # binding uniqueness is enforced by the existing ledger.
                cur.execute("""UPDATE nexus_family_pilot_events SET delivery_state='accepted'
                    WHERE clinic_id=%s AND event_digest=%s AND sender_digest=%s
                      AND delivery_state IN ('attempted','unknown','accepted')
                    RETURNING delivery_state""", (clinic_id, event_digest, sender_digest))
                if cur.fetchone() != ('accepted',):
                    raise ValueError('No matching attempted reply')
                result = bind_accepted_reply(cur, event_digest=event_digest,
                    clinic_id=clinic_id, phone_id=phone_id, sender_digest=sender_digest,
                    provider_id=provider_id, digest_key=digest_key)
        # No success escapes until context exit has acknowledged the commit.
    except Exception:
        raise ReplyBindingError('Reply binding not acknowledged') from None
    return dict(result, committed=True, acceptance_recorded=True)
