"""Read-only adapter for an independently authenticated server session.

NOT a login provider or session issuer. The host must supply a trusted session
repository with current revocation/authorization state, and a WSGI server that
establishes HTTPS/Host without trusting client forwarding headers. It must issue
__Host-nexus_operator_session with Secure, HttpOnly, Path=/, no Domain, and
SameSite=Lax for the top-level OAuth callback. Cookie attributes cannot be proven
from a request. No credentials, grants, network, database or cookies are created.
The repository receives only a domain-separated digest, never the bearer cookie.
"""
from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
import re
from urllib.parse import urlsplit

from .google_oauth_backend_http import OperatorContext

COOKIE_NAME = '__Host-nexus_operator_session'
_TOKEN = re.compile(r'[A-Za-z0-9_-]{43,128}\Z')
_COOKIE_NAME = re.compile(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+\Z")


class OperatorSessionRejected(PermissionError):
    """Fixed public failure; never disclose cookie, context or backend errors."""


@dataclass(frozen=True, repr=False)
class AuthenticatedOperatorSession:
    """Trusted repository record, not caller-supplied authentication evidence.

    The upstream authenticator owns login, MFA policy, session fixation defense,
    issuance, renewal, revocation and permission changes. This record is only its
    current lookup result; constructing one does NOT authenticate a human.
    """
    context: OperatorContext
    authenticated_at: datetime
    revoked: bool
    google_link_authorized: bool


def _aware(value):
    return (type(value) is datetime and value.tzinfo is not None
            and value.utcoffset() is not None)


class GoogleOAuthOperatorSessionResolver:
    """Lookup-only trusted host adapter. Revalidates time after repository I/O.

    load_session_by_digest(bytes) must read current server-owned state and return
    AuthenticatedOperatorSession or None. It must not auto-enroll, issue or renew.
    Client identity/tenant/Google-account headers and query values are ignored.
    The lookup must be bounded by the host's timeout/rate-limit policy.
    """
    def __init__(self, *, origin, load_session_by_digest,
                 clock=lambda: datetime.now(timezone.utc)):
        try:
            if type(origin) is not str or len(origin) > 300:
                raise ValueError()
            parsed = urlsplit(origin)
            if (parsed.scheme != 'https' or not parsed.hostname
                    or parsed.username is not None or parsed.password is not None
                    or parsed.port not in (None, 443) or parsed.path
                    or parsed.query or parsed.fragment
                    or any(ord(c) < 33 or ord(c) > 126 for c in origin)
                    or '\\' in origin
                    or not callable(load_session_by_digest) or not callable(clock)):
                raise ValueError()
        except Exception:
            raise ValueError('Invalid trusted operator session configuration') from None
        self._host = parsed.netloc
        self._load = load_session_by_digest
        self._clock = clock

    def __repr__(self):
        return 'GoogleOAuthOperatorSessionResolver(<trusted dependencies>)'

    def __call__(self, environ):
        try:
            if (type(environ) is not dict
                    or environ.get('wsgi.url_scheme') != 'https'
                    or environ.get('HTTP_HOST') != self._host):
                raise ValueError()
            raw = environ.get('HTTP_COOKIE')
            if (type(raw) is not str or not 1 <= len(raw) <= 8192
                    or any(ord(c) < 32 or ord(c) > 126 for c in raw)):
                raise ValueError()
            cookies = {}
            parts = raw.split(';')
            if len(parts) > 64:
                raise ValueError()
            for part in parts:
                name, separator, value = part.strip(' ').partition('=')
                # Reject duplicates even for other names: no parser disagreement.
                if (not separator or not _COOKIE_NAME.fullmatch(name)
                        or name in cookies or ',' in value or '"' in value
                        or '\\' in value or ' ' in value):
                    raise ValueError()
                cookies[name] = value
            token = cookies.get(COOKIE_NAME)
            if type(token) is not str or not _TOKEN.fullmatch(token):
                raise ValueError()
            before = self._clock()
            if not _aware(before):
                raise ValueError()
            digest = sha256(b'nexus-operator-session-v1\x00' + token.encode('ascii')).digest()
            record = self._load(digest)
            now = self._clock()  # a session can expire while lookup is in flight
            if (not _aware(now) or now < before
                    or type(record) is not AuthenticatedOperatorSession
                    or type(record.context) is not OperatorContext
                    or record.revoked is not False
                    or record.google_link_authorized is not True
                    or not _aware(record.authenticated_at)
                    or not record.authenticated_at <= before <= now < record.context.expires_at):
                raise ValueError()
            return record.context
        except Exception:
            raise OperatorSessionRejected('Operator session required') from None
