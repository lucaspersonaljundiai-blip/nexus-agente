"""Pure, per-message image presentation attestations; never send authority.

The owner records this seal atomically with a new outbox intent. Historical
verification checks its immutable binding and approved asset, without consulting
today's media validity or provider. Fresh media authority is required at SEND.
"""
from datetime import datetime, timezone
import hashlib
import hmac
import json
import re

from .v8_session_image import validate_presentation


class PresentationUnavailable(PermissionError):
    pass


def presentation_event_ref(message_key):
    if (type(message_key) is not str
            or re.fullmatch(r'[A-Za-z0-9_.:-]{1,256}', message_key) is None):
        raise PresentationUnavailable('Bound presentation identity required')
    return 'presentation:' + hashlib.sha256(message_key.encode('ascii')).hexdigest()


def _deadline(value):
    if value is None:
        return None
    stamp = datetime.fromisoformat(value) if type(value) is str else value
    if type(stamp) is not datetime or stamp.tzinfo is None or stamp.utcoffset() is None:
        raise ValueError()
    return stamp.astimezone(timezone.utc).isoformat(timespec='microseconds').replace('+00:00', 'Z')


def seal_presentation(session_id, plan, *, digest_key):
    """Bind one canonical descriptor to this session's exact durable intent."""
    try:
        if (type(session_id) is not str
                or re.fullmatch(r'[A-Za-z0-9_.:-]{1,256}', session_id) is None
                or type(plan) is not dict or type(digest_key) is not bytes
                or not 32 <= len(digest_key) <= 8192
                or type(plan['payload']) is not dict or type(plan['actions']) is not list):
            raise ValueError()
        presentation_event_ref(plan['message_key'])
        descriptor = validate_presentation(plan['presentation'])
        if descriptor != plan['presentation']:
            raise ValueError()
        document = dict(domain='nexus-v8-message-presentation-v1', session_id=session_id,
            message_key=plan['message_key'], presentation=descriptor,
            payload=plan['payload'], actions=plan['actions'], expires_at=_deadline(plan['expires_at']))
        raw = json.dumps(document, sort_keys=True, separators=(',', ':'),
                         ensure_ascii=True, allow_nan=False).encode('ascii')
        if len(raw) > 65536:
            raise ValueError()
        return hmac.new(digest_key, raw, hashlib.sha256).hexdigest()
    except Exception:
        raise PresentationUnavailable('Bound presentation seal unavailable') from None


def resolve_presentation(receipt, *, session_id, digest_key):
    """Return an authenticated historical descriptor or None for exact legacy.

    Payload content is never used to choose a media ID or authorize a variant.
    Missing metadata means legacy; its caller still reconstructs and compares
    the complete legacy payload. A malformed or partial seal always fails.
    """
    try:
        if type(receipt) is not dict:
            raise ValueError()
        descriptor, seal = receipt.get('presentation'), receipt.get('presentation_hmac')
        if descriptor is None and seal is None:
            return None
        if type(seal) is not str or re.fullmatch(r'[0-9a-f]{64}', seal) is None:
            raise ValueError()
        expected = seal_presentation(session_id, receipt, digest_key=digest_key)
        if not hmac.compare_digest(seal, expected):
            raise ValueError()
        return validate_presentation(descriptor)
    except Exception:
        raise PresentationUnavailable('Recorded presentation unavailable') from None
