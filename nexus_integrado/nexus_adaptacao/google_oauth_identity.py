"""Optional Google identity verification boundary for explicit OIDC profile.

No login, network or credential discovery. HTTP may call this only through its
explicit OIDC profile; default readonly scope behavior remains unchanged. Trusted
host must supply an authenticated OperatorContext, a one-use claimed OIDC intent,
and fresh Google signing certificates obtained through an approved trusted path.
The default readonly exchange has no ID token/nonce and cannot use this boundary.
The optional local-tested OIDC profile preserves both, but activating its openid
grant against Google remains a separately approved future operation.
Google ``sub`` (not email/authuser/hd) must be enrolled in the explicit allowlist.
The host context expected_google_account must contain this subject, NOT the email
used by legacy HTTP test fixtures; migration/enrollment is an explicit future gate.
Requiring at_hash deliberately rejects flows that do not supply grant binding.
"""
from dataclasses import dataclass, field
from datetime import datetime
from hashlib import sha256
from base64 import urlsafe_b64encode
import re
import secrets
from types import MappingProxyType
from .google_oauth_backend_http import OperatorContext


class IdentityRejected(PermissionError):
    """Sanitized failure: never expose JWT claims or upstream exception text."""


@dataclass(frozen=True, repr=False)
class IdentityIntent:
    # Created/stored by trusted host, not from callback/header/query parameters.
    context: OperatorContext
    nonce: str = field(repr=False)
    expires_at: datetime


@dataclass(frozen=True, repr=False)
class VerifiedGoogleIdentity:
    operator_id: str
    clinic_id: str
    calendar_id: str
    subject: str = field(repr=False)
    # Not a token-vault receipt and not proof of Calendar access.


def _aware(value):
    return isinstance(value, datetime) and value.tzinfo is not None and value.utcoffset() is not None


def _text(value, minimum=1, maximum=512):
    return type(value) is str and minimum <= len(value) <= maximum


class GoogleIdentityVerifier:
    def __init__(self, *, client_id, certificates, certificates_valid_until, allowlist):
        # All configuration is server-trusted. No permissive defaults or discovery.
        if not _text(client_id) or not _aware(certificates_valid_until):
            raise ValueError('Invalid identity verifier configuration')
        if (type(certificates) is not dict or not 1 <= len(certificates) <= 32 or
                any(not _text(k, 1, 256) or not _text(v, 32, 16384)
                    for k, v in certificates.items())):
            raise ValueError('Invalid trusted certificate bundle')
        if type(allowlist) is not frozenset or any(
                type(row) is not tuple or len(row) != 4 or
                any(not _text(v) for v in row) for row in allowlist):
            raise ValueError('Explicit operator/clinic/calendar/subject allowlist required')
        self.client_id = client_id
        self.certificates = MappingProxyType(dict(certificates))
        self.certificates_valid_until = certificates_valid_until
        self.allowlist = allowlist

    def verify(self, *, id_token, access_token, intent, context, now):
        """Verify only; host MUST atomically consume intent before this call.

        This method does not authenticate operators, consume state, store tokens,
        or return the HTTP composition's VerifiedAccountBinding. Repeated calls
        are possible: replay protection remains the host intent store's duty.
        ``now`` is a trusted host clock; google-auth ALSO checks the system clock.
        """
        try:
            if (type(context) is not OperatorContext or type(intent) is not IdentityIntent
                    or type(intent.context) is not OperatorContext or not _aware(now)
                    or not _aware(intent.expires_at)
                    or now >= min(intent.expires_at, context.expires_at,
                                  intent.context.expires_at, self.certificates_valid_until)):
                raise ValueError()
            for name in ('session_id', 'operator_id', 'clinic_id', 'calendar_id',
                         'expected_google_account', 'csrf_token'):
                if not secrets.compare_digest(getattr(context, name).encode(),
                                              getattr(intent.context, name).encode()):
                    raise ValueError()
            if (not _text(intent.nonce, 32, 128) or
                    re.fullmatch(r'[A-Za-z0-9_-]+', intent.nonce) is None or
                    not _text(id_token, 1, 16384) or not _text(access_token, 1, 8192)):
                raise ValueError()
            # Official library only. Missing dependency is a rejection, not fallback.
            from google.auth import jwt
            header = jwt.decode_header(id_token)
            if (header.get('alg') != 'RS256' or header.get('kid') not in self.certificates
                    or 'crit' in header or 'jku' in header or 'jwk' in header or 'x5u' in header):
                raise ValueError()
            claims = jwt.decode(id_token, certs=dict(self.certificates), verify=True,
                                audience=self.client_id, clock_skew_in_seconds=0)
            if (claims.get('iss') not in ('accounts.google.com', 'https://accounts.google.com')
                    or claims.get('aud') != self.client_id
                    or ('azp' in claims and claims['azp'] != self.client_id)
                    or type(claims.get('iat')) is not int or type(claims.get('exp')) is not int
                    or not claims['iat'] <= now.timestamp() < claims['exp']
                    or ('nbf' in claims and (type(claims['nbf']) is not int
                                            or claims['nbf'] > now.timestamp()))):
                raise ValueError()
            subject = claims.get('sub')
            nonce = claims.get('nonce')
            at_hash = claims.get('at_hash')
            if (not _text(subject, 1, 255) or subject != context.expected_google_account
                    or (context.operator_id, context.clinic_id, context.calendar_id,
                        subject) not in self.allowlist
                    or not _text(nonce) or not secrets.compare_digest(nonce.encode(), intent.nonce.encode())
                    or not _text(at_hash)):
                raise ValueError()
            expected_hash = urlsafe_b64encode(sha256(access_token.encode('ascii')).digest()[:16]).rstrip(b'=')
            if not secrets.compare_digest(at_hash.encode('ascii'), expected_hash):
                raise ValueError()
            return VerifiedGoogleIdentity(context.operator_id, context.clinic_id,
                                          context.calendar_id, subject)
        except Exception:
            raise IdentityRejected('Google identity verification rejected') from None
