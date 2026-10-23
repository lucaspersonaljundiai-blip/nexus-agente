"""Assemble existing OAuth boundaries in a strictly disabled preparation mode.

This is NOT an operational deployment or human login. No configuration discovery,
secret loading, credential generation, migration, networking or activation API.
All sensitive/configured dependencies must come from an independently approved
host. Import exposes only the existing safe 503 application. Calling the factory
validates structural compatibility, not live identity, database, keys or Google.
A separately reviewed activation/deployment change remains mandatory.
"""
from datetime import datetime, timezone
from urllib.parse import urlsplit

from .google_oauth_backend_http import GoogleOAuthBackend, application
from .google_oauth_identity import GoogleIdentityVerifier
from .google_oauth_official_exchange import GoogleWebClientSecret
from .google_oauth_operator_session import GoogleOAuthOperatorSessionResolver
from .google_oauth_pg_storage import EnvelopeCipher, PostgresOAuthStorage
from .google_oauth_readonly_preflight import GoogleOAuthReadOnlyPreflight


class OAuthCompositionRejected(ValueError):
    """Sanitized setup error; dependency/configuration values are never echoed."""


def preparation_status():
    """Fixed diagnostic, not a probe and not authorization to deploy or connect."""
    return {
        'mode': 'disabled_preparation',
        'human_login_verified': False,
        'google_connected': False,
        'production_ready': False,
        'exchange_enabled': False,
        'calendar_reads': 0,
        'calendar_writes': 0,
        'pending_gates': [
            'approved_operator_authentication_and_session_repository',
            'approved_google_subject_and_calendar_binding',
            'trusted_google_certificates_refresh',
            'approved_secret_custody_and_postgres_schema',
            'approved_https_callback_deployment',
            'explicit_live_consent_authorization',
        ],
    }


def build_disabled_backend(*, client, operator_resolver, identity_verifier,
                           allowed_calendars_by_clinic, connect, cipher,
                           index_key, flow_factory,
                           clock=lambda: datetime.now(timezone.utc)):
    """Wire OIDC+PG components without invoking any side-effect dependency.

    Returns GoogleOAuthBackend with exchange_enabled=False, always 503 until a
    separately reviewed activation implementation is provided. There is no flag
    here to turn it on. It is only a local construction/compatibility boundary.

    connect, cipher's key provider and flow_factory are NOT probed. This preserves
    the no-I/O contract but cannot prove their safety, credentials, schema, TLS,
    key separation or timeouts. They need independent operational review.
    operator_resolver only reads previously authenticated sessions; supplying it
    does not establish that a real upstream authenticator exists.
    """
    try:
        if (type(client) is not GoogleWebClientSecret
                or type(operator_resolver) is not GoogleOAuthOperatorSessionResolver
                or type(identity_verifier) is not GoogleIdentityVerifier
                or type(cipher) is not EnvelopeCipher
                or not callable(connect) or not callable(flow_factory)
                or not callable(clock)):
            raise ValueError()
        now = clock()
        if (type(now) is not datetime or now.tzinfo is None
                or now.utcoffset() is None
                or now >= identity_verifier.certificates_valid_until
                or identity_verifier.client_id != client.client_id
                or not identity_verifier.allowlist
                or operator_resolver._host != urlsplit(client.redirect_uri).netloc):
            raise ValueError()
        storage = PostgresOAuthStorage(connect, cipher, clock=clock,
            index_key=index_key, identity_profile_enabled=True)
        preflight = GoogleOAuthReadOnlyPreflight(
            client_id=client.client_id, redirect_uri=client.redirect_uri,
            allowed_calendars_by_clinic=allowed_calendars_by_clinic,
            state_store=storage, identity_profile_enabled=True)
        for operator_id, clinic_id, calendar_id, subject in identity_verifier.allowlist:
            if calendar_id not in preflight.allowed.get(clinic_id, ()):
                raise ValueError()
        # Conversely, no configured calendar is left without a subject binding.
        covered = {(row[1], row[2]) for row in identity_verifier.allowlist}
        if covered != {(clinic, calendar) for clinic, calendars in
                       preflight.allowed.items() for calendar in calendars}:
            raise ValueError()
        return GoogleOAuthBackend(
            preflight=preflight, client=client, resolve_operator=operator_resolver,
            identity_profile_enabled=True, identity_verifier=identity_verifier,
            vault=storage, intents=storage, flow_factory=flow_factory,
            exchange_enabled=False, clock=clock)
    except Exception:
        raise OAuthCompositionRejected('OAuth composition unavailable') from None
