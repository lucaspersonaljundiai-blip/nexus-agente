"""NEXUS offline Google OAuth mock completion: authorization -> scoped test grant.

Consumes the existing single-use OAuth state, then validates an in-memory
SYNTHETIC token response before constructing ClinicGoogleReadGrant.

Never accepts a real Google access token, real authorization code, user data
or a network transport. This contract models validation only. It does not
exchange codes, authenticate a Google account, read a calendar, persist tokens,
or enable Google. Real exchange needs the official SDK + authenticated server,
trusted Google token/identity validation, KMS, revocation and LGPD review.

Use any returned mock grant ONLY with refresh_scoped_google_fixtures and an
explicit injected fake page loader; NEVER pass it to a real network reader.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
import re
import secrets

from .google_clinic_reader import ClinicGoogleReadGrant
from .google_gate import CalendarScope
from .google_oauth_callback_offline import parse_google_callback_query
from .google_oauth_readonly_preflight import GoogleOAuthReadOnlyPreflight, _READ_SCOPE

_MOCK_CODE = re.compile(r"mock\.google\.code\.[0-9a-f]{32}\Z")
_MOCK_TOKEN = re.compile(r"mock\.google\.access\.[0-9a-f]{32}\Z")
_MOCK_SUBJECT = re.compile(r"mock\.google\.subject\.[0-9a-f]{32}\Z")


@dataclass(frozen=True)
class MockGoogleSDKReceipt:
    """Fixture response from a MOCK SDK; not evidence of real provider consent."""
    access_token: str = field(repr=False)
    token_type: str
    scopes: tuple[str, ...]
    expires_in: int
    audience_client_id: str
    google_subject_fixture: str

    def __repr__(self) -> str:
        return ("MockGoogleSDKReceipt(access_token=<redacted>, "
                "token_type=<mock>, scopes=<mock>, expires_in=<mock>, "
                "audience_client_id=<mock>, google_subject_fixture=<mock>)")


@dataclass(frozen=True)
class MockGoogleActivationResult:
    """In-memory test grant, deliberately never marked production connected."""
    test_grant: ClinicGoogleReadGrant = field(repr=False, compare=False)
    state_consumed: bool
    fixture_grant_ready: bool = True
    google_connected: bool = False
    provider_identity_verified: bool = False
    token_exchange_performed: bool = False
    provider_calls_made: int = 0
    calendar_writes: int = 0
    simulation_only: bool = True


def complete_mock_google_oauth(*, preflight: GoogleOAuthReadOnlyPreflight,
                               raw_query: str, trusted_state: str,
                               server_pkce_verifier: str,
                               clinic_id: str, selected_calendar: str,
                               calendar_scopes: tuple[CalendarScope, ...],
                               receipt: MockGoogleSDKReceipt,
                               trusted_mock_subject: str,
                               now: datetime,
                               operator_authorized_upstream: bool,
                               clinic_consented_upstream: bool
                               ) -> MockGoogleActivationResult:
    """Consume state exactly once then validate a strict fictional token.

    All caller arguments here are TEST fixtures; upstream booleans do not
    authenticate either clinic or user. No callback code is exposed or saved.
    """
    if type(preflight) is not GoogleOAuthReadOnlyPreflight:
        raise TypeError("Pré-consentimento Google fictício obrigatório")
    if (operator_authorized_upstream is not True or
            clinic_consented_upstream is not True):
        raise PermissionError("Autorização fictícia da clínica incompleta")
    if (type(clinic_id) is not str or
            selected_calendar not in preflight.allowed.get(clinic_id, ())):
        raise PermissionError("Clínica ou agenda não autorizada")
    if (type(calendar_scopes) is not tuple or not calendar_scopes or
            any(type(s) is not CalendarScope for s in calendar_scopes) or
            {s.calendar_id for s in calendar_scopes} != preflight.allowed[clinic_id]
            or len(calendar_scopes) != len(preflight.allowed[clinic_id])
            or len({(s.professional_id,s.unit_id) for s in calendar_scopes})
               != len(calendar_scopes)):
        raise PermissionError("Mapeamento clínico incompleto")
    if (type(now) is not datetime or now.tzinfo is None or
            now.utcoffset() is None):
        raise ValueError("Relógio com fuso obrigatório")
    parsed = parse_google_callback_query(raw_query)
    if type(trusted_state) is not str or not secrets.compare_digest(parsed.state, trusted_state):
        raise PermissionError("Estado não pertence à sessão confiável")
    if parsed.provider_declined:
        # A refused Google consent also invalidates its one-time CSRF state.
        preflight.consume_callback(
            state=parsed.state, pkce_verifier=server_pkce_verifier,
            clinic_id=clinic_id, calendar_id=selected_calendar,
            now=now, code_received=False, callback_error=True,
        )
        raise PermissionError("Consentimento fictício recusado")
    if (not parsed.received_code or type(parsed._code) is not str
            or not _MOCK_CODE.fullmatch(parsed._code)):
        raise PermissionError("Somente código OAuth sintético permitido")

    # From here onward, a malformed/mock provider response burns the grant;
    # repeated response attempts cannot silently activate another account.
    preflight.consume_callback(
        state=parsed.state, pkce_verifier=server_pkce_verifier,
        clinic_id=clinic_id, calendar_id=selected_calendar,
        now=now, code_received=True, callback_error=False,
    )

    if type(receipt) is not MockGoogleSDKReceipt:
        raise PermissionError("Resposta simulada de SDK obrigatória")
    if (type(receipt.access_token) is not str or
            not _MOCK_TOKEN.fullmatch(receipt.access_token)
            or receipt.token_type != "Bearer"
            or type(receipt.scopes) is not tuple
            or receipt.scopes != (_READ_SCOPE,)
            or type(receipt.expires_in) is not int
            or not 180 < receipt.expires_in <= 3600
            or receipt.audience_client_id != preflight.client_id
            or type(receipt.google_subject_fixture) is not str
            or not _MOCK_SUBJECT.fullmatch(receipt.google_subject_fixture)
            or type(trusted_mock_subject) is not str
            or not _MOCK_SUBJECT.fullmatch(trusted_mock_subject)
            or not secrets.compare_digest(
                receipt.google_subject_fixture, trusted_mock_subject)):
        raise PermissionError("SDK fictício incompatível: não ativar agenda")

    sorted_scopes = tuple(sorted(
        calendar_scopes,
        key=lambda s: (s.calendar_id, s.professional_id, s.unit_id)
    ))
    grant = ClinicGoogleReadGrant(
        clinic_id=clinic_id,
        calendar_ids=tuple(s.calendar_id for s in sorted_scopes),
        calendar_scopes=sorted_scopes,
        granted_scopes=(_READ_SCOPE,),
        expires_at=now+timedelta(seconds=receipt.expires_in),
        bearer_token=receipt.access_token,
        clinic_consented_upstream=True,
        operator_authorized_upstream=True,
        integration_paused=False,
        fixture_only=True,
    )
    return MockGoogleActivationResult(
        test_grant=grant, state_consumed=True,
    )
