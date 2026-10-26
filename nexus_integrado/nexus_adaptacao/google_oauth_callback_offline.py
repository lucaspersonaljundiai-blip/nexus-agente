"""Offline NEXUS Google OAuth callback parser/one-use-state bridge.

Parses ONLY a simulated HTTPS callback QUERY. No HTTP server, Google calls,
token exchange, token persistence, clinical data, billing or calendar reads.
Untrusted callback fields never authenticate a Google user. In production,
the real OAuth SDK must exchange the confidential authorization code using
server-held PKCE/client credentials and verify the granted identity/scope.

This bridge is useful for proving that duplicate query params, CSRF state
mismatches, provider denials, replays and mixed success/error responses
cannot accidentally activate calendar access. Do not log raw callback URLs.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
import re
import secrets
from urllib.parse import parse_qsl

from .google_oauth_readonly_preflight import (
    GoogleOAuthReadOnlyPreflight, _READ_SCOPE, _STATE,
)

_ALLOWED = frozenset((
    "state", "code", "scope", "authuser", "prompt", "hd", "iss",
    "error", "error_description", "error_uri",
))
_PERCENT_BAD = re.compile(r"%(?![0-9A-Fa-f]{2})")
_ERROR = re.compile(r"[a-z][a-z0-9_]{2,79}\Z")
_DIGITS = re.compile(r"[0-9]{1,3}\Z")


@dataclass(frozen=True)
class ParsedGoogleCallback:
    """Never expose authorization code or sensitive callback in repr."""
    state: str = field(repr=False)
    received_code: bool
    provider_declined: bool
    scope_returned: bool
    _code: str | None = field(default=None, repr=False, compare=False)
    simulation_only: bool = True


def parse_google_callback_query(raw_query: str, *,
                                identity_profile_enabled: bool = False) -> ParsedGoogleCallback:
    """Reject ambiguous callback parsing; never echo query to callers."""
    if type(identity_profile_enabled) is not bool:
        raise ValueError("Explicit callback scope profile required")
    if type(raw_query) is not str or not 1 <= len(raw_query) <= 8192:
        raise ValueError("Callback OAuth inválido")
    if (any(ord(c) < 33 or ord(c) > 126 for c in raw_query)
            or "#" in raw_query or "?" in raw_query
            or _PERCENT_BAD.search(raw_query)):
        raise ValueError("Callback OAuth contém formato inválido")
    try:
        fields = parse_qsl(
            raw_query, keep_blank_values=True, strict_parsing=True,
            encoding="utf-8", errors="strict", max_num_fields=12)
    except (ValueError, UnicodeDecodeError) as exc:
        raise ValueError("Callback OAuth ambíguo ou malformado") from exc
    if not fields or len(fields) != len({k for k, _ in fields}):
        raise ValueError("Parâmetro OAuth ausente ou repetido")
    params = dict(fields)
    if (not set(params) <= _ALLOWED
            or any(not 0 < len(v) <= 4096 for v in params.values())
            or any(any(ord(c) < 32 or ord(c) == 127 for c in v)
                   for v in params.values())):
        raise ValueError("Parâmetro OAuth não permitido")
    # Optional RFC 9207 response metadata. Exact configured issuer only; this
    # query value never replaces signed ID-token/nonce/access-token verification.
    if "iss" in params and params["iss"] != "https://accounts.google.com":
        raise PermissionError("Emissor de resposta OAuth inválido")
    state = params.get("state")
    if type(state) is not str or not _STATE.fullmatch(state):
        raise PermissionError("Estado OAuth obrigatório e opaco")
    if "scope" in params:
        # Scope order is not significant. Only the trusted server profile may
        # permit openid; redirect fields still never prove a token's grant.
        expected = {_READ_SCOPE, "openid"} if identity_profile_enabled else {_READ_SCOPE}
        scopes = params["scope"].split(" ")
        if len(scopes) != len(expected) or set(scopes) != expected:
            raise PermissionError("Escopo OAuth não é leitura mínima")
    if "authuser" in params and not _DIGITS.fullmatch(params["authuser"]):
        raise ValueError("Índice authuser inválido")
    if "prompt" in params and params["prompt"] not in ("consent", "none", "select_account"):
        raise ValueError("Prompt OAuth inválido")
    is_error = "error" in params
    code = params.get("code")
    if is_error:
        if code is not None or not _ERROR.fullmatch(params["error"]):
            raise PermissionError("Callback misturou erro e autorização")
    else:
        if (type(code) is not str or not 10 <= len(code) <= 4096
                or any(not 33 <= ord(c) <= 126 or c in "#?&="
                       for c in code)):
            raise PermissionError("Código OAuth ausente ou inválido")
        if "error_description" in params or "error_uri" in params:
            raise PermissionError("Metadados de erro em sucesso OAuth")
    return ParsedGoogleCallback(
        state=state, received_code=not is_error,
        provider_declined=is_error, scope_returned="scope" in params,
        _code=code,
    )


def consume_google_callback_offline(
        preflight: GoogleOAuthReadOnlyPreflight, *,
        raw_query: str, expected_state: str, server_pkce_verifier: str,
        clinic_id: str, calendar_id: str, now: datetime) -> dict:
    """Use trusted session expectation and burn one OAuth state on callback.

    Note: expected_state and server_pkce_verifier MUST come from the trusted
    backend session, never a field in a browser request. A matching code does
    not prove OAuth succeeded. No code/token is returned by this function.
    """
    if type(preflight) is not GoogleOAuthReadOnlyPreflight:
        raise TypeError("Pré-autorização Google obrigatória")
    callback = parse_google_callback_query(
        raw_query, identity_profile_enabled=preflight.identity_profile_enabled)
    if (type(expected_state) is not str or
            not secrets.compare_digest(callback.state, expected_state)):
        raise PermissionError("Estado OAuth não pertence à sessão")
    # Google may return a provider refusal; consume the state once anyway.
    result = preflight.consume_callback(
        state=callback.state, pkce_verifier=server_pkce_verifier,
        clinic_id=clinic_id, calendar_id=calendar_id, now=now,
        code_received=callback.received_code,
        callback_error=callback.provider_declined,
    )
    return {
        "state_consumed": result["state"] == "consumed",
        "clinic_id": clinic_id, "calendar_id": calendar_id,
        "code_exchanged": False,
        "provider_identity_verified": False,
        "google_connected": False,
        "calendar_reads": 0, "calendar_writes": 0,
        "requires_server_sdk_code_exchange": True,
        "simulation_only": True,
    }
