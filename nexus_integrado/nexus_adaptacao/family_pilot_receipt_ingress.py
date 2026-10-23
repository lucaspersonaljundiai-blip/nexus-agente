"""Review-only signed receipt ingress; not wired into any runtime or sender.

No outbound transport, environment access, schema installation or automatic
retry. A trusted host supplies routes/secrets and a psycopg-compatible connection
factory whose context manager commits on clean exit, rolls back on error and
closes. A result is returned only after that context acknowledges commit.
An exception after commit leaves an unknown outcome; replay is idempotent.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import re

from .integration_envelope import inspect_signed_webhook, _reject_duplicate_json_fields
from .family_pilot_receipts import record_verified_receipt

_PHONE = '1368227223044885'
_RECIPIENT = re.compile(r'[0-9]{10,15}\Z')
_PROVIDER = re.compile(r'wamid\.[A-Za-z0-9._:+/=-]{1,234}\Z')


class ReceiptPersistenceError(RuntimeError):
    """No successful commit acknowledgement; never a permission to send."""


def _nonfinite(_):
    raise ValueError('Non-finite JSON forbidden')


def persist_signed_receipt(connection_factory, *, raw: bytes, signature: str,
                           app_secret: bytes, clinic_phone_ids: dict[str, str],
                           clinic_id: str, digest_key: bytes) -> dict:
    """Authenticate/route/validate before DB access, then commit one observation.

    Supports exactly one status in one change/entry for the fixed Meta test
    number. Messages/mixed batches fail closed. Receipt recipient is derived
    exclusively from the signed bytes; caller cannot substitute a contact.
    Delivery correlation still requires an existing accepted-response binding.
    HMAC validity does not by itself establish a real Meta-origin test.
    """
    if (type(clinic_id) is not str or not 0 < len(clinic_id) <= 200 or
            type(digest_key) is not bytes or len(digest_key) < 32 or
            type(clinic_phone_ids) is not dict or clinic_phone_ids.get(clinic_id) != _PHONE):
        raise ValueError('Invalid trusted receipt configuration')
    route = inspect_signed_webhook(raw, signature, app_secret=app_secret,
                                   clinic_phone_ids=clinic_phone_ids)
    if route['clinic_id'] != clinic_id or route['item_count'] != 1:
        raise PermissionError('Receipt route or count rejected')
    try:
        body = json.loads(raw, object_pairs_hook=_reject_duplicate_json_fields,
                          parse_constant=_nonfinite)
        entries = body['entry']
        if len(entries) != 1 or len(entries[0]['changes']) != 1:
            raise ValueError()
        value = entries[0]['changes'][0]['value']
        statuses = value.get('statuses')
        if value.get('messages', []) != [] or type(statuses) is not list or len(statuses) != 1:
            raise ValueError()
        status = statuses[0]
        if type(status) is not dict:
            raise ValueError()
        recipient, provider_id, state = status.get('recipient_id'), status.get('id'), status.get('status')
        if (type(recipient) is not str or not _RECIPIENT.fullmatch(recipient) or
                type(provider_id) is not str or not _PROVIDER.fullmatch(provider_id) or
                type(state) is not str or state not in ('sent', 'delivered', 'read', 'failed')):
            raise ValueError()
    except (ValueError, TypeError, KeyError, IndexError, AttributeError):
        raise ValueError('Invalid signed receipt') from None
    sender_digest = hmac.new(digest_key,
        ('family_contact\0' + clinic_id + '\0' + recipient).encode('utf-8'),
        hashlib.sha256).hexdigest()
    try:
        with connection_factory() as conn:
            if getattr(conn, 'autocommit', None) is not False:
                raise ValueError('Transactional connection required')
            with conn.cursor() as cur:
                result = record_verified_receipt(cur, provider_state=state,
                    clinic_id=clinic_id, phone_id=_PHONE, sender_digest=sender_digest,
                    provider_id=provider_id, digest_key=digest_key)
        # Context exit, including commit, must succeed before returning evidence.
    except Exception:
        raise ReceiptPersistenceError('Receipt persistence not acknowledged') from None
    return dict(result, committed=True)
