"""Isolated WRITE code exchange + signed identity verification, default OFF.

Not an enrollment endpoint, state issuer, token vault, write grant or consent
policy. No production caller or durable WRITE intent repository is configured.
A trusted host must independently authorize an operation and supply the atomic
WRITE-purpose claim implementation below. Never adapt readonly intent/vault
records into this profile. Nothing here returns CurrentCreateAuthorization.
"""
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import re
import secrets
from urllib.parse import parse_qsl

from .google_oauth_backend_http import OperatorContext
from .google_oauth_callback_offline import parse_google_callback_query
from .google_oauth_identity import GoogleIdentityVerifier, IdentityIntent
from .google_oauth_official_exchange import GoogleWebClientSecret

from .google_oauth_readonly_preflight import _WRITE_SCOPE as WRITE_SCOPE, calendar_scope_profile
WRITE_SCOPES = calendar_scope_profile(write=True,identity_profile_enabled=True)
WRITE_PURPOSE = 'nexus-google-write-oauth-v1'
_OPAQUE = re.compile(r'[A-Za-z0-9_-]{43,128}\Z')
_VERIFIER = re.compile(r'[A-Za-z0-9._~-]{43,128}\Z')
_TOKEN = re.compile(r'[!-~]{32,4096}\Z')


@dataclass(frozen=True, repr=False)
class WriteEnrollmentBinding:
    """Server-owned metadata persisted INSIDE the encrypted one-use intent."""
    enrollment_reference: str
    professional_id: str
    unit_id: str
    policy_ref: str
    policy_revision: int
    consent_ref: str
    credential_ref: str


def _validate_enrollment_binding(value):
    if (type(value) is not WriteEnrollmentBinding
            or type(value.policy_revision) is not int or not 1<=value.policy_revision<=9223372036854775807
            or any(type(item) is not str or not 1<=len(item)<=250
                   or any(not 33<=ord(c)<=126 for c in item)
                   for item in (value.enrollment_reference,value.professional_id,value.unit_id,
                                value.policy_ref,value.consent_ref,value.credential_ref))
            or len(value.policy_ref)>128 or len(value.credential_ref)!=64
            or any(c not in '0123456789abcdef' for c in value.credential_ref)):
        raise ValueError()


@dataclass(frozen=True, repr=False)
class ClaimedWriteOAuthIntent:
    """Return value of a trusted DURABLE claim, not request/approval evidence.

    Repository must atomically match state + exact authenticated context and
    WRITE_PURPOSE, consume before returning, and refuse expired/replayed claims.
    It must bind ALL fields at issuance, store PKCE securely, and return only
    after commit acknowledgement. An uncertain claim must fail without retry.
    This dataclass alone cannot establish durability or authentication.
    """
    context: OperatorContext
    state: str = field(repr=False)
    pkce_verifier: str = field(repr=False)
    nonce: str = field(repr=False)
    client_id: str
    redirect_uri: str
    expires_at: datetime
    scopes: tuple[str, ...]
    purpose: str
    enrollment_binding: WriteEnrollmentBinding | None = None


@dataclass(frozen=True, repr=False)
class VerifiedPendingWriteTokens:
    """Sensitive transient result, NOT consent, durable proof or write authority.

    Subject and access-token binding were verified with signed OIDC evidence.
    Persistence, current clinic/human write consent, policy and any grant remain
    separate missing gates. No serialization/logging; ID token is not retained.
    """
    operator_id: str
    clinic_id: str
    calendar_id: str
    google_account: str = field(repr=False)
    access_token: str = field(repr=False, compare=False)
    refresh_token: str = field(repr=False, compare=False)
    expires_at: datetime
    granted_scopes: tuple[str, ...]
    oauth_client_id: str | None = field(default=None, repr=False)

    def __repr__(self):
        return 'VerifiedPendingWriteTokens(<redacted>, write_authorized=False, stored=False)'


class WriteExchangeRejected(PermissionError):
    pass


def _aware(value):
    if type(value) is not datetime or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError()
    return value


def _parse_write_callback(raw):
    # The readonly parser remains completely unchanged. Validate original bytes
    # and WRITE scope metadata before delegating the remaining callback grammar.
    if (type(raw) is not str or not 1 <= len(raw) <= 8192
            or any(not 33 <= ord(c) <= 126 for c in raw)
            or '#' in raw or '?' in raw or re.search(r'%(?![0-9A-Fa-f]{2})', raw)):
        raise ValueError()
    fields = parse_qsl(raw, keep_blank_values=True, strict_parsing=True,
                       encoding='utf-8', errors='strict', max_num_fields=12)
    if len(fields) != len({key for key, _ in fields}):
        raise ValueError()
    params = dict(fields)
    if 'scope' in params:
        scopes = params['scope'].split(' ')
        if len(scopes) != 2 or set(scopes) != set(WRITE_SCOPES):
            raise ValueError()
    # Keep all other raw syntax unchanged (no normalizing untrusted input).
    segments = raw.split('&')
    remainder = '&'.join(segment for segment, (key, _) in zip(segments, fields)
                         if key != 'scope')
    return parse_google_callback_query(remainder)


def exchange_and_verify_write_code(*, context, raw_callback_query, client,
        identity_verifier, claim_write_intent, flow_factory, clock, enabled=False):
    """One attempted exchange after a durable one-use WRITE claim.

    claim_write_intent(state=..., context=..., now=..., purpose=...) must satisfy
    ClaimedWriteOAuthIntent's repository contract. There is no default claim or
    network fallback. flow_factory must be Google's official Flow-compatible
    trusted constructor; tests inject a fake token endpoint, never live Google.
    Provider I/O receives explicit timeout/redirect restrictions. Retries after
    uncertain claim/exchange are forbidden; restart requires a fresh approval.
    """
    try:
        if (enabled is not True or type(context) is not OperatorContext
                or type(client) is not GoogleWebClientSecret
                or type(identity_verifier) is not GoogleIdentityVerifier
                or identity_verifier.client_id != client.client_id
                or not all(callable(dep) for dep in (claim_write_intent, flow_factory, clock))):
            raise ValueError()
        started = _aware(clock())
        certificate_deadline = _aware(identity_verifier.certificates_valid_until)
        if started >= min(context.expires_at, certificate_deadline):
            raise ValueError()
        callback = _parse_write_callback(raw_callback_query)
        intent = claim_write_intent(state=callback.state, context=context,
                                    now=started, purpose=WRITE_PURPOSE)
        if (type(intent) is not ClaimedWriteOAuthIntent or intent.context != context
                or intent.purpose != WRITE_PURPOSE or intent.scopes != WRITE_SCOPES
                or (intent.client_id, intent.redirect_uri) != (client.client_id, client.redirect_uri)
                or type(intent.state) is not str or not _OPAQUE.fullmatch(intent.state)
                or not secrets.compare_digest(intent.state, callback.state)
                or type(intent.pkce_verifier) is not str or not _VERIFIER.fullmatch(intent.pkce_verifier)
                or type(intent.nonce) is not str or not _OPAQUE.fullmatch(intent.nonce)):
            raise ValueError()
        deadline = min(_aware(intent.expires_at), context.expires_at, certificate_deadline)
        last = started
        def current():
            nonlocal last
            now = _aware(clock())
            if now < last or now >= min(deadline, _aware(identity_verifier.certificates_valid_until)):
                raise ValueError()
            last = now
            return now
        current()
        if callback.provider_declined or not callback.received_code or not callback._code:
            raise ValueError()
        config = {'web': {'client_id': client.client_id, 'client_secret': client.client_secret,
            'auth_uri': 'https://accounts.google.com/o/oauth2/v2/auth',
            'token_uri': 'https://oauth2.googleapis.com/token',
            'redirect_uris': [client.redirect_uri]}}
        flow = flow_factory(config, scopes=list(WRITE_SCOPES), state=intent.state,
            code_verifier=intent.pkce_verifier, autogenerate_code_verifier=False)
        flow.redirect_uri = client.redirect_uri
        current()  # factory/configuration work must not consume the deadline
        flow.fetch_token(code=callback._code, timeout=10, allow_redirects=False)
        credentials = flow.credentials
        token, refresh = credentials.token, credentials.refresh_token
        scopes, expiry = credentials.granted_scopes, credentials.expiry
        if (type(token) is not str or not _TOKEN.fullmatch(token)
                or type(refresh) is not str or not _TOKEN.fullmatch(refresh)
                or type(scopes) not in (tuple, list, set) or len(scopes) != 2
                or set(scopes) != set(WRITE_SCOPES) or type(expiry) is not datetime):
            raise ValueError()
        if expiry.tzinfo is None:
            expiry = expiry.replace(tzinfo=timezone.utc)
        expiry = _aware(expiry)
        now = current()
        if now + timedelta(minutes=5) >= expiry:
            raise ValueError()
        identity = identity_verifier.verify(id_token=credentials.id_token, access_token=token,
            intent=IdentityIntent(intent.context, intent.nonce, deadline), context=context, now=now)
        if current() + timedelta(minutes=5) >= expiry:
            raise ValueError()
        return VerifiedPendingWriteTokens(identity.operator_id, identity.clinic_id,
            identity.calendar_id, identity.subject, token, refresh, expiry, WRITE_SCOPES, client.client_id)
    except Exception:
        # Never expose provider bodies, callback, PKCE, JWT or secret exceptions.
        raise WriteExchangeRejected('Write OAuth exchange unavailable; do not retry this callback') from None
