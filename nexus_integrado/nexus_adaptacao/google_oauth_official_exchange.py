"""Official Google web-server OAuth *exchange* adapter, disabled by default.

Unlike the previous mock-only consent flow, this adapter CAN use Google's
official google-auth-oauthlib Flow when a trusted operator separately enables
the network, configures a real Web OAuth client, and approves the operation.

NO network is made when disabled, and the module cannot read calendars, write
events, persist tokens, or declare a clinic production-connected. It returns
temporary tokens in memory, marked PENDING verified clinic-account binding and
secure token-vault storage. Never log callback URLs, tokens or OAuth exceptions.

Production must use an authenticated operator session and secure PKCE storage,
verify account-to-clinic ownership independently, encrypt tokens in KMS, enforce
clinic/calendar allowlist per read, implement revocation/audit, and pass LGPD
review. The booleans are trust attestations, NOT authentication mechanisms.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import re
import secrets
from typing import Callable

from .google_oauth_callback_offline import parse_google_callback_query
from .google_oauth_readonly_preflight import (
    GoogleOAuthReadOnlyPreflight, _READ_SCOPE, _CLIENT, _validate_redirect,
)

_PRINTABLE_TOKEN = re.compile(r"[!-~]{32,4096}\Z")
_CLIENT_SECRET = re.compile(r"[!-~]{8,1024}\Z")


@dataclass(frozen=True, repr=False)
class GoogleWebClientSecret:
    """Confidential OAuth web client supplied from server-side secret storage."""
    client_id: str
    client_secret: str = field(repr=False)
    redirect_uri: str

    def __post_init__(self):
        if (type(self.client_id) is not str or
                not _CLIENT.fullmatch(self.client_id)):
            raise ValueError("Client ID Google inválido")
        if (type(self.client_secret) is not str or
                not _CLIENT_SECRET.fullmatch(self.client_secret)):
            raise ValueError("Client secret Google inválido")
        _validate_redirect(self.redirect_uri)

    def __repr__(self):
        return "GoogleWebClientSecret(<redacted>)"


@dataclass(frozen=True, repr=False)
class PendingClinicGoogleTokens:
    """SENSITIVE memory-only exchange result, not a connected clinic."""
    clinic_id: str
    calendar_id: str
    access_token: str = field(repr=False, compare=False)
    refresh_token: str = field(repr=False, compare=False)
    expires_at: datetime
    granted_scopes: tuple[str, ...]
    oauth_code_exchanged: bool = True
    google_account_verified: bool = False
    vault_storage_complete: bool = False
    google_connected: bool = False
    patient_data_accessed: bool = False
    calendar_writes: int = 0
    id_token: str | None = field(default=None, repr=False, compare=False)

    def __repr__(self):
        return ("PendingClinicGoogleTokens(<redacted>, "
                "google_connected=False, vault_storage_complete=False)")


def exchange_google_web_code_pending(
        *, preflight: GoogleOAuthReadOnlyPreflight,
        client: GoogleWebClientSecret,
        raw_callback_query: str,
        expected_state_from_server: str,
        pkce_verifier_from_server: str,
        clinic_id: str,
        calendar_id: str,
        now: datetime,
        trusted_operator_approved: bool,
        live_exchange_explicitly_enabled: bool = False,
        flow_factory: Callable | None = None,
) -> PendingClinicGoogleTokens:
    """Perform a one-use code exchange only after TWO trusted opt-in gates.

    In unit tests, inject a fake Flow factory that never makes a request.
    In a real backend, without an injected factory, use google-auth-oauthlib
    1.5.0. Default scopes remain readonly; the opt-in OIDC profile also requires
    openid and preserves its transient ID token. No profile activates itself.
    The actual Google account/clinic must subsequently be verified by
    a separately authenticated enrollment process; no read is enabled here.

    A denied/failed provider callback burns the state. A failed exchange must
    restart authorization; DO NOT retry an uncertain code exchange.
    """
    if (trusted_operator_approved is not True or
            live_exchange_explicitly_enabled is not True):
        raise PermissionError("OAuth externo desativado; autorização explícita obrigatória")
    if type(preflight) is not GoogleOAuthReadOnlyPreflight:
        raise TypeError("Pré-consentimento Google obrigatório")
    if type(client) is not GoogleWebClientSecret:
        raise TypeError("Cliente OAuth Web confiável obrigatório")
    if (client.client_id != preflight.client_id or
            client.redirect_uri != preflight.redirect_uri):
        raise PermissionError("Cliente/redirect diferem da autorização iniciada")
    if (type(clinic_id) is not str or
            type(calendar_id) is not str or
            calendar_id not in preflight.allowed.get(clinic_id, ())):
        raise PermissionError("Clínica ou calendário não autorizado")
    if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("Horário confiável com fuso obrigatório")
    if (type(expected_state_from_server) is not str or
            type(pkce_verifier_from_server) is not str):
        raise PermissionError("Sessão autenticada/PKCE ausentes")
    callback = parse_google_callback_query(
        raw_callback_query, identity_profile_enabled=preflight.identity_profile_enabled)
    if not secrets.compare_digest(callback.state, expected_state_from_server):
        raise PermissionError("Estado OAuth não confere com a sessão")
    if callback.provider_declined:
        preflight.consume_callback(
            state=callback.state,
            pkce_verifier=pkce_verifier_from_server,
            clinic_id=clinic_id, calendar_id=calendar_id, now=now,
            code_received=False, callback_error=True,
        )
        raise PermissionError("Consentimento Google recusado")
    if not callback.received_code or not callback._code:
        raise PermissionError("Código OAuth não recebido")

    # Atomically consume the intent BEFORE any external request. An uncertain
    # outcome cannot be replayed using the same code/state.
    preflight.consume_callback(
        state=callback.state,
        pkce_verifier=pkce_verifier_from_server,
        clinic_id=clinic_id, calendar_id=calendar_id, now=now,
        code_received=True, callback_error=False,
    )

    if flow_factory is None:
        try:
            from google_auth_oauthlib.flow import Flow
        except ImportError as exc:
            raise RuntimeError("Dependência OAuth Google ausente") from None
        flow_factory = Flow.from_client_config
    elif not callable(flow_factory):
        raise TypeError("Fábrica OAuth inválida")

    client_config = {"web": {
        "client_id": client.client_id,
        "client_secret": client.client_secret,
        "auth_uri": "https://accounts.google.com/o/oauth2/v2/auth",
        "token_uri": "https://oauth2.googleapis.com/token",
        "redirect_uris": [client.redirect_uri],
    }}
    requested_scopes = (_READ_SCOPE, "openid") if preflight.identity_profile_enabled else (_READ_SCOPE,)
    try:
        flow = flow_factory(
            client_config, scopes=list(requested_scopes), state=callback.state,
            code_verifier=pkce_verifier_from_server,
            autogenerate_code_verifier=False,
        )
        flow.redirect_uri = client.redirect_uri
        # The official Flow knows the code verifier, redirect and web client.
        flow.fetch_token(code=callback._code)
        credentials = flow.credentials
    except Exception:
        # Provider exceptions may contain HTTP response body, auth code,
        # client secret or URLs. Never leak their text or exception chain.
        raise PermissionError("Falha na troca OAuth; iniciar novo consentimento") from None

    token = getattr(credentials, "token", None)
    refresh = getattr(credentials, "refresh_token", None)
    granted = getattr(credentials, "granted_scopes", None)
    expiry = getattr(credentials, "expiry", None)
    if (type(token) is not str or not _PRINTABLE_TOKEN.fullmatch(token)
            or type(refresh) is not str or not _PRINTABLE_TOKEN.fullmatch(refresh)
            or not isinstance(granted, (tuple, list, set))
            or len(granted) != len(requested_scopes) or set(granted) != set(requested_scopes)
            or not isinstance(expiry, datetime)):
        raise PermissionError("Credenciais/escopos insuficientes; não ativar Google")
    identity_token = getattr(credentials, "id_token", None) if preflight.identity_profile_enabled else None
    if preflight.identity_profile_enabled and (type(identity_token) is not str or
                                               not 1 <= len(identity_token) <= 16384):
        raise PermissionError("Google identity evidence missing")
    # google-auth may provide timezone-naive UTC datetimes.
    if expiry.tzinfo is None:
        expiry = expiry.replace(tzinfo=timezone.utc)
    if expiry.astimezone(timezone.utc) <= now.astimezone(timezone.utc) + timedelta(minutes=5):
        raise PermissionError("Token Google próximo de expirar; não ativar Google")
    return PendingClinicGoogleTokens(
        clinic_id=clinic_id, calendar_id=calendar_id,
        access_token=token, refresh_token=refresh,
        expires_at=expiry, granted_scopes=requested_scopes, id_token=identity_token,
    )
