"""External, memory-only issuer for ONE identity read; no I/O or transport.

Import and default construction never generate a key. Activation belongs to an
authorized operator in a process OUTSIDE the executor that trusts the public key.
Python reference disposal is not a guarantee of memory zeroization or isolation.
"""
import json
import math
import re
import threading
import time

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

DOMAIN = b'nexus-identity-read-v1\0'
SESSION_SECONDS = 600


class IssuerError(ValueError):
    """Sanitized failure; callers must not dump local variables or envelopes."""


def _new_private_key():
    return Ed25519PrivateKey.generate()


def _canonical(value):
    # Matches runtime.canonical; interoperability is checked against IdentityAdmin.
    return json.dumps(value, sort_keys=True, separators=(',', ':')).encode('utf-8')


class IdentityReadIssuer:
    """One key and one emission attempt in one process, without persistence.

    Public policy must be installed by the authorized host BEFORE issue().
    No key export/import, disk/env access, network, daemon, CLI or logging.
    Deadline is checked on issue, not a background key eraser; always close.
    """
    __slots__ = ('__key', '__policy', '__deadline', '__lock')
    domain = DOMAIN
    operation = 'github_identity_read'

    def authorization_binding(self):
        return {}

    def validate_audience(self, audience):
        pass

    def __init__(self, *, enabled=False, audience=None, account_login=None,
                 account_id=None):
        self.__key = None
        self.__lock = threading.Lock()
        if enabled is not True:
            raise IssuerError('issuer_disabled')
        if (type(audience) is not str or not re.fullmatch(r'[A-Za-z0-9_.:-]{1,100}', audience)
                or type(account_login) is not str
                or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9-]{0,38}', account_login)
                or type(account_id) is not int or account_id <= 0):
            raise IssuerError('invalid_issuer_policy')
        self.validate_audience(audience)
        started = time.monotonic()
        if not math.isfinite(started):
            raise IssuerError('invalid_issuer_clock')
        self.__deadline = started + SESSION_SECONDS
        try:
            key = _new_private_key()
            public = key.public_key().public_bytes(
                serialization.Encoding.Raw, serialization.PublicFormat.Raw).hex()
            self.__policy = dict(audience=audience, account_login=account_login,
                                 account_id=account_id, public_key_hex=public,
                                 capability_kind='github_user')
            self.__key = key
        except Exception:
            raise IssuerError('issuer_initialization_failed') from None

    def __repr__(self):
        return '<IdentityReadIssuer>'

    def __reduce_ex__(self, protocol):
        raise TypeError('issuer_not_serializable')

    def public_policy(self):
        """Returns only the public host policy, as a defensive copy."""
        return dict(self.__policy)

    def issue(self, *, authorization_id, ttl_seconds=60):
        """Return an envelope as bytes, once. Failure also consumes the session.

        Do not print/store this short-lived bearer capability. The caller sends
        it only to the approved HTTPS endpoint; no automatic retry is provided.
        """
        with self.__lock:
            key, self.__key = self.__key, None
            if key is None:
                raise IssuerError('issuer_unavailable')
            try:
                mono = time.monotonic()
                if not math.isfinite(mono) or mono >= self.__deadline:
                    raise IssuerError('issuer_expired')
                if (type(authorization_id) is not str
                        or not re.fullmatch(r'[A-Za-z0-9_.:-]{1,100}', authorization_id)
                        or type(ttl_seconds) is not int or not 1 <= ttl_seconds <= 60):
                    raise IssuerError('invalid_issuer_request')
                now = time.time()
                if type(now) not in (int, float) or not math.isfinite(now) or int(now) <= 0:
                    raise IssuerError('invalid_issuer_clock')
                issued = int(now)
                policy = self.__policy
                authorization = dict(operation=self.operation,
                    audience=policy['audience'], account_login=policy['account_login'],
                    account_id=policy['account_id'], authorization_id=authorization_id,
                    issued_at=issued, expires_at=issued + ttl_seconds)
                authorization.update(self.authorization_binding())
                signature = key.sign(self.domain + _canonical(authorization))
                return _canonical(dict(authorization=authorization,
                                       signature_hex=signature.hex()))
            except IssuerError:
                raise
            except Exception:
                raise IssuerError('issuer_failed') from None
            finally:
                key = None  # Drop references; NOT a claim of secure zeroization.

    def close(self):
        with self.__lock:
            self.__key = None

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()
