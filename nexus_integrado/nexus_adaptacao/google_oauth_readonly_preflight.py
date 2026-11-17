"""OFFLINE Google Calendar OAuth read-only consent/session preflight.

No provider requests, tokens, credentials, patient details, events or calendar
writes. Google OAuth grants access at the account/scope level; a calendar
allowlist must ALSO be enforced for *every* subsequent API read by the existing
google_clinic_reader. This preflight does not prove who the consenting user is.

Production integration must run the Google-supported OAuth library in a
trusted HTTPS server with authenticated operator session, verified redirect,
secure server-side PKCE verifier storage, encrypted refresh tokens, revocation,
and per-clinic audit. Do not expose the upstream-attestation boolean via HTTP.
"""
from __future__ import annotations

from contextlib import closing, contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from hashlib import sha256
from base64 import urlsafe_b64encode
from pathlib import Path
from types import MappingProxyType
from urllib.parse import urlencode, urlsplit
import re
import secrets
import sqlite3

_GOOGLE_AUTH = "https://accounts.google.com/o/oauth2/v2/auth"
_READ_SCOPE = "https://www.googleapis.com/auth/calendar.events.readonly"
_WRITE_SCOPE = "https://www.googleapis.com/auth/calendar.events"


def calendar_scope_profile(*, write=False, identity_profile_enabled=False):
    """Canonical existing OAuth profiles; not authorization or scope negotiation.

    Keep the complete granted profile, including openid. WRITE enrollment still
    requires its existing OIDC profile; legacy grants remain consumer-compatible.
    """
    if type(write) is not bool or type(identity_profile_enabled) is not bool:
        raise ValueError('Explicit scope profile required')
    return ((_WRITE_SCOPE if write else _READ_SCOPE),) + (('openid',) if identity_profile_enabled else ())


def is_calendar_scope_profile(scopes, *, write=False):
    return type(scopes) is tuple and scopes in (
        calendar_scope_profile(write=write),
        calendar_scope_profile(write=write,identity_profile_enabled=True))
_CLINIC = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}\Z")
_STATE = re.compile(r"[A-Za-z0-9_-]{35,128}\Z")
_VERIFIER = re.compile(r"[A-Za-z0-9._~-]{43,128}\Z")
_CLIENT = re.compile(r"[A-Za-z0-9._-]{1,220}\.apps\.googleusercontent\.com\Z")


def _aware(value: datetime) -> datetime:
    if (not isinstance(value, datetime) or value.tzinfo is None
            or value.utcoffset() is None):
        raise ValueError("Relógio com fuso obrigatório")
    return value


def _digest(text: str) -> str:
    return sha256(text.encode("ascii")).hexdigest()


def oidc_nonce_for_verifier(verifier: str) -> str:
    """Domain-separated from PKCE S256; derived only from server-stored randomness.

    No independent nonce storage or schema migration. Never expose the verifier.
    Only the explicit future OIDC profile may use this nonce in consent URLs.
    """
    if type(verifier) is not str or not _VERIFIER.fullmatch(verifier):
        raise ValueError("Invalid server PKCE verifier")
    return urlsafe_b64encode(sha256(b"nexus-google-oidc-nonce-v1\x00" +
                                  verifier.encode("ascii")).digest()).rstrip(b"=").decode("ascii")


def _validate_redirect(uri: str) -> str:
    if not isinstance(uri, str) or len(uri) > 300:
        raise ValueError("URI de retorno inválida")
    try:
        x = urlsplit(uri)
        if (x.scheme != "https" or not x.netloc or not x.hostname
                or x.username is not None or x.password is not None
                or x.port not in (None, 443) or x.query or x.fragment
                or not x.path.startswith("/") or
                any(ord(c) < 33 or ord(c) > 126 for c in uri)
                or "\\" in uri):
            raise ValueError("URI de retorno deve ser HTTPS exata")
    except (ValueError, UnicodeError) as exc:
        raise ValueError("URI de retorno inválida") from exc
    return uri


@dataclass(frozen=True)
class OAuthReadOnlyStart:
    authorization_url: str = field(repr=False)
    state: str = field(repr=False)
    pkce_verifier: str = field(repr=False)
    expires_at: datetime
    read_only_scope: str = _READ_SCOPE
    provider_requests_made: int = 0
    calendar_events_written: int = 0
    simulation_only: bool = True


class GoogleOAuthReadOnlyPreflight:
    """Single-use authorization intent with explicit persistence injection.

    SQLite remains the backward-compatible local default. A trusted state_store
    can supply atomic issue/consume persistence without opening a local DB.

    Explicit immutable allowlists are configured by a trusted NEXUS process,
    never supplied by the OAuth callback or by clinic/patient browser input.
    """

    def __init__(self, db_path: str | Path | None = None, *,
                 allowed_calendars_by_clinic: dict[str, tuple[str, ...]],
                 client_id: str, redirect_uri: str, state_store=None,
                 identity_profile_enabled=False):
        if type(identity_profile_enabled) is not bool:
            raise ValueError("Explicit identity profile required")
        self.identity_profile_enabled = identity_profile_enabled
        if not isinstance(allowed_calendars_by_clinic, dict):
            raise ValueError("Configuração de clínicas obrigatória")
        if not _CLIENT.fullmatch(client_id) if isinstance(client_id, str) else True:
            raise ValueError("Cliente OAuth Google inválido")
        self.client_id = client_id
        self.redirect_uri = _validate_redirect(redirect_uri)
        if not allowed_calendars_by_clinic:
            raise ValueError("Calendários de testes não configurados")
        permitted = {}
        for clinic, calendar_ids in allowed_calendars_by_clinic.items():
            if (not isinstance(clinic, str) or not _CLINIC.fullmatch(clinic)
                    or type(calendar_ids) is not tuple or not calendar_ids
                    or len(calendar_ids) > 100
                    or any(not isinstance(cid, str) or not cid.strip()
                           or cid.strip().lower() in
                           ("primary", "personal", "default", "principal")
                           or len(cid) > 250 for cid in calendar_ids)
                    or len(set(calendar_ids)) != len(calendar_ids)):
                raise ValueError("Clínica/agendas permitidas inválidas")
            permitted[clinic] = frozenset(calendar_ids)
        self.allowed = MappingProxyType(permitted)
        self._state_store = state_store
        if state_store is not None:
            if db_path is not None or any(not callable(getattr(state_store, method, None))
                                         for method in ("issue_preflight", "consume_preflight")):
                raise ValueError("Explicit unambiguous state store required")
            self.path = None
            return
        if db_path is None:
            raise ValueError("Explicit state persistence required")
        self.path = Path(db_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connection() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS google_oauth_readonly_intents (
                    state_sha256 TEXT PRIMARY KEY,
                    verifier_sha256 TEXT NOT NULL,
                    clinic_id TEXT NOT NULL,
                    calendar_id TEXT NOT NULL,
                    client_id TEXT NOT NULL,
                    redirect_uri TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    state TEXT NOT NULL CHECK(state IN ('issued','consumed'))
                );
            """)

    @contextmanager
    def _connection(self):
        with closing(sqlite3.connect(
                str(self.path), timeout=10, isolation_level=None)) as db:
            db.execute("PRAGMA busy_timeout=10000")
            yield db

    @contextmanager
    def _write(self):
        with self._connection() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                yield db
                db.execute("COMMIT")
            except BaseException:
                db.execute("ROLLBACK")
                raise

    def _state_digest(self, state):
        # Scope profile is bound to persisted state: cross-profile callbacks fail.
        return _digest(("oidc-openid-v1\x00" if self.identity_profile_enabled else "") + state)

    def begin(self, *, clinic_id: str, calendar_id: str, now: datetime,
              operator_authorized_upstream: bool) -> OAuthReadOnlyStart:
        if operator_authorized_upstream is not True:
            raise PermissionError("Operador autenticado deve autorizar consentimento")
        if (not isinstance(clinic_id, str) or
                calendar_id not in self.allowed.get(clinic_id, ())):
            raise PermissionError("Clínica ou calendário não autorizado")
        current = _aware(now)
        # Random values generated inside the trusted server. No identifiers
        # or protected information are embedded in either random secret.
        state = secrets.token_urlsafe(32)
        verifier = secrets.token_urlsafe(64)
        if not _STATE.fullmatch(state) or not _VERIFIER.fullmatch(verifier):
            raise RuntimeError("Gerador de segredo inválido")
        challenge = urlsafe_b64encode(sha256(verifier.encode("ascii")).digest()
                                   ).rstrip(b"=").decode("ascii")
        expires_at = current + timedelta(minutes=10)
        if self._state_store is not None:
            self._state_store.issue_preflight(
                state_hash=self._state_digest(state), verifier_hash=_digest(verifier),
                clinic_id=clinic_id, calendar_id=calendar_id,
                client_id=self.client_id, redirect_uri=self.redirect_uri,
                expires_at=expires_at)
        else:
            with self._write() as db:
                db.execute("""
                    INSERT INTO google_oauth_readonly_intents VALUES
                    (?, ?, ?, ?, ?, ?, ?, 'issued')
                """, (self._state_digest(state), _digest(verifier), clinic_id, calendar_id,
                      self.client_id, self.redirect_uri, expires_at.isoformat()))
        parameters = {
            "client_id": self.client_id,
            "redirect_uri": self.redirect_uri,
            "response_type": "code",
            "scope": " ".join(calendar_scope_profile(identity_profile_enabled=self.identity_profile_enabled)),
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "access_type": "offline",
            # Explicit enrollment requires a refresh token even when this
            # account previously consented. Never weaken token validation or
            # silently retry an authorization-code exchange instead.
            "prompt": "consent",
            "include_granted_scopes": "false",
        }
        if self.identity_profile_enabled:
            parameters["nonce"] = oidc_nonce_for_verifier(verifier)
        url = _GOOGLE_AUTH + "?" + urlencode(parameters)
        return OAuthReadOnlyStart(url, state, verifier, expires_at)

    def consume_callback(self, *, state: str, pkce_verifier: str,
                         clinic_id: str, calendar_id: str, now: datetime,
                         code_received: bool, callback_error: bool = False) -> dict:
        """Match known state and trusted server-stored PKCE proof just once.

        A boolean code_received is NOT verification of a Google code. The
        future trusted OAuth library must validate and exchange the actual
        code, verify returned granted scopes and account identity, and enforce
        the calendar allowlist again. Never accept pkce_verifier from a URL,
        form field or user text. Read it from secure backend session storage.
        """
        if (type(state) is not str or not _STATE.fullmatch(state)
                or type(pkce_verifier) is not str
                or not _VERIFIER.fullmatch(pkce_verifier)):
            raise PermissionError("Estado ou prova de origem inválidos")
        if (not isinstance(clinic_id, str) or
                calendar_id not in self.allowed.get(clinic_id, ())):
            raise PermissionError("Identidade da clínica ou agenda inválida")
        if type(code_received) is not bool or type(callback_error) is not bool:
            raise ValueError("Resultado de callback inválido")
        current = _aware(now)
        if self._state_store is not None:
            consumed = self._state_store.consume_preflight(
                state_hash=self._state_digest(state), verifier_hash=_digest(pkce_verifier),
                clinic_id=clinic_id, calendar_id=calendar_id,
                client_id=self.client_id, redirect_uri=self.redirect_uri, now=current)
            if consumed is not True:
                raise PermissionError("State store did not confirm atomic consumption")
        else:
            with self._write() as db:
                row = db.execute("""
                    SELECT verifier_sha256, clinic_id, calendar_id,
                           client_id, redirect_uri, expires_at, state
                    FROM google_oauth_readonly_intents WHERE state_sha256=?
                """, (self._state_digest(state),)).fetchone()
                if row is None:
                    raise PermissionError("Consentimento não iniciado")
                stored_verifier, clinic, calendar, client, redirect, expiry, status = row
                if (not secrets.compare_digest(stored_verifier, _digest(pkce_verifier))
                        or clinic != clinic_id or calendar != calendar_id
                        or client != self.client_id or redirect != self.redirect_uri
                        or status != "issued" or
                        current >= datetime.fromisoformat(expiry)):
                    raise PermissionError("Consentimento expirado, usado ou não vinculado")
                db.execute("""UPDATE google_oauth_readonly_intents
                    SET state='consumed' WHERE state_sha256=?""", (self._state_digest(state),))
        if callback_error or not code_received:
            raise PermissionError("Provedor recusou ou não devolveu autorização")
        return {
            "state": "consumed",
            "clinic_id": clinic_id, "calendar_id": calendar_id,
            "read_only_scope_requested": _READ_SCOPE,
            "code_must_be_exchanged_by_trusted_library": True,
            "oauth_completed": False,
            "google_connected": False,
            "provider_requests_made": 0, "events_written": 0,
            "simulation_only": True,
        }

