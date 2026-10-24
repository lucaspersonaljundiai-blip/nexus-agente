"""HTTP composition of the existing read-only Google OAuth modules.

Not a deployable login system. A trusted host must supply authenticated sessions,
account/clinic verification, secure token storage and a shared intent store.
The supplied memory intent store is for isolated single-process tests only.
No environment credentials, outbound transport, token logging or calendar access
are implemented here. The default WSGI application is deliberately unavailable.
Upstream proxy/access logs MUST omit query strings and cookies on these routes.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from hashlib import sha256
import json
import secrets
from threading import Lock
from typing import Callable, Protocol
from urllib.parse import urlsplit

from .google_oauth_callback_offline import parse_google_callback_query
from .google_oauth_official_exchange import (
    GoogleWebClientSecret, PendingClinicGoogleTokens,
    exchange_google_web_code_pending,
)
from .google_oauth_readonly_preflight import GoogleOAuthReadOnlyPreflight


@dataclass(frozen=True, repr=False)
class OperatorContext:
    """Issued by host authentication; NEVER construct from request headers."""
    session_id: str = field(repr=False)
    operator_id: str
    clinic_id: str
    calendar_id: str
    expected_google_account: str = field(repr=False)
    csrf_token: str = field(repr=False)
    expires_at: datetime

    def __post_init__(self):
        for value in (self.session_id, self.operator_id, self.clinic_id,
                      self.calendar_id, self.expected_google_account,
                      self.csrf_token):
            if type(value) is not str or not 1 <= len(value) <= 512:
                raise ValueError("Invalid trusted context")
        if len(self.session_id) < 32 or len(self.csrf_token) < 32:
            raise ValueError("Opaque session and CSRF proof required")
        _aware(self.expires_at)


@dataclass(frozen=True, repr=False)
class VerifiedAccountBinding:
    """Attestation from an independent trusted verifier, not callback fields."""
    clinic_id: str
    calendar_id: str
    google_account: str = field(repr=False)


@dataclass(frozen=True)
class VaultReceipt:
    """Storage acknowledgement; never return a token or raw storage locator."""
    clinic_id: str
    calendar_id: str
    stored: bool


class TokenVault(Protocol):
    def store(self, tokens: PendingClinicGoogleTokens,
              binding: VerifiedAccountBinding) -> VaultReceipt: ...


@dataclass(frozen=True, repr=False)
class _Intent:
    context: OperatorContext
    state: str = field(repr=False)
    verifier: str = field(repr=False)
    expires_at: datetime


def _aware(now):
    if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("Aware server clock required")
    return now


def _same_binding(a, b):
    return all(secrets.compare_digest(getattr(a, key).encode("utf-8"),
                                     getattr(b, key).encode("utf-8"))
               for key in ("session_id", "operator_id", "clinic_id",
                           "calendar_id", "expected_google_account"))


class MemoryIntentStore:
    """Bounded, atomic claim for local tests. Not durable or multi-worker safe.

    PKCE is transient in memory, never serialized. Process restart forces a new
    authorization. Production needs a protected shared store implementing these
    semantics, with expiry and atomic take bound to the authenticated session.
    Enrollment locks survive new sessions but NOT process restart in this fake.
    A production store must durably preserve unknown-storage locks and require
    privileged reconciliation. There is intentionally no HTTP unlock endpoint.
    """
    def __init__(self, capacity=256):
        if type(capacity) is not int or not 1 <= capacity <= 10000:
            raise ValueError("Invalid capacity")
        self.capacity = capacity
        self._items = {}
        self._held_bindings = set()
        self._lock = Lock()

    @staticmethod
    def _binding(context):
        return context.clinic_id, context.calendar_id, context.expected_google_account

    def binding_available(self, context):
        with self._lock:
            return self._binding(context) not in self._held_bindings

    def acquire_binding(self, context):
        with self._lock:
            key = self._binding(context)
            if key in self._held_bindings:
                raise PermissionError("Enrollment in progress or reconciliation required")
            self._held_bindings.add(key)

    def release_binding(self, context):
        with self._lock:
            self._held_bindings.discard(self._binding(context))

    def put(self, intent, now):
        key = sha256(intent.state.encode("ascii")).digest()
        with self._lock:
            self._items = {k: v for k, v in self._items.items()
                           if v.expires_at > now}
            if len(self._items) >= self.capacity or key in self._items:
                raise PermissionError("Intent store unavailable")
            self._items[key] = intent

    def take(self, state, context, now):
        key = sha256(state.encode("ascii")).digest()
        with self._lock:
            intent = self._items.get(key)
            if (intent is None or not _same_binding(intent.context, context)):
                raise PermissionError("Invalid session binding")
            # Burn before any exchange, including expiry/decline/provider error.
            del self._items[key]
            if now >= intent.expires_at or now >= context.expires_at:
                raise PermissionError("Expired authorization")
            return intent


def _response(start_response, status, payload, headers=()):
    body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    start_response(status, [
        ("Content-Type", "application/json; charset=utf-8"),
        ("Content-Length", str(len(body))),
        ("Cache-Control", "no-store"), ("Pragma", "no-cache"),
        ("Referrer-Policy", "no-referrer"),
        ("X-Content-Type-Options", "nosniff"),
        ("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'"),
        *headers,
    ])
    return [body]


def application(environ, start_response):
    """Safe default entrypoint: configuration does not happen on import."""
    return _response(start_response, "503 Service Unavailable", {
        "error": "oauth_backend_not_configured", "google_connected": False,
        "production_ready": False,
    })


class GoogleOAuthBackend:
    """WSGI boundary with all trust dependencies injected by the host.

    resolve_operator(environ) must authenticate a secure, server-managed session
    and enforce operator authorization. It must NOT trust X-operator/clinic/etc.
    verify_account(tokens, context) must independently prove the Google account
    and clinic binding. A browser's authuser/hd/scope does not do that.
    vault.store must encrypt at rest and enforce binding; its receipt acknowledges
    storage, not durability/security proof. Test doubles only prove composition.

    flow_factory is REQUIRED: no hidden fallback to a real provider. Production
    enablement also requires a deployment-reviewed server-side gate. The scope
    defaults to calendar.events.readonly. The separate explicit OIDC profile adds
    openid only when configured by the trusted host; no calendar capability is
    enabled here and real grant activation requires separate approval.
    """
    def __init__(self, *, preflight: GoogleOAuthReadOnlyPreflight,
                 client: GoogleWebClientSecret, resolve_operator: Callable,
                 verify_account: Callable | None = None, vault: TokenVault, intents,
                 flow_factory: Callable, exchange_enabled=False,
                 identity_profile_enabled=False, identity_verifier=None,
                 clock=lambda: datetime.now(timezone.utc)):
        if (type(preflight) is not GoogleOAuthReadOnlyPreflight or
                type(client) is not GoogleWebClientSecret or
                not all(callable(c) for c in
                        (resolve_operator, flow_factory, clock)) or
                not callable(getattr(vault, "store", None)) or
                not all(callable(getattr(intents, k, None)) for k in (
                    "put", "take", "binding_available", "acquire_binding", "release_binding"))):
            raise TypeError("Explicit trusted dependencies required")
        if (type(identity_profile_enabled) is not bool or
                identity_profile_enabled != preflight.identity_profile_enabled):
            raise ValueError("Matching explicit scope profile required")
        if identity_profile_enabled:
            from .google_oauth_identity import GoogleIdentityVerifier
            if (type(identity_verifier) is not GoogleIdentityVerifier or
                    identity_verifier.client_id != client.client_id or verify_account is not None):
                raise TypeError("Official identity verifier required; legacy attestation forbidden")
        elif not callable(verify_account) or identity_verifier is not None:
            raise TypeError("Legacy verifier required only for readonly profile")
        self.identity_profile_enabled = identity_profile_enabled
        self.identity_verifier = identity_verifier
        if (client.client_id != preflight.client_id or
                client.redirect_uri != preflight.redirect_uri):
            raise ValueError("Exact client and redirect binding required")
        parsed = urlsplit(client.redirect_uri)
        if parsed.path in ("/oauth/google/start", "/oauth/google/status"):
            raise ValueError("Dedicated callback path required")
        self.callback_path = parsed.path
        self.origin = "https://" + parsed.netloc
        self.preflight, self.client = preflight, client
        self.resolve_operator, self.verify_account = resolve_operator, verify_account
        self.vault, self.intents, self.flow_factory = vault, intents, flow_factory
        self.enabled, self.clock = exchange_enabled is True, clock

    def __call__(self, environ, start_response):
        # Keep transport failures outside application error handlers. This
        # boundary emits a small buffered JSON response, not a streaming body.
        prepared = []
        def prepare(status, headers):
            prepared.append((status, headers))
        try:
            body = self._handle(environ, prepare)
            if len(prepared) != 1:
                raise ValueError("Invalid buffered response")
        except Exception:
            # A failed host dependency may include secrets in its exception.
            # Never let that reach a WSGI exception/access logger.
            return _response(start_response, "503 Service Unavailable", {
                "error": "oauth_backend_unavailable", "google_connected": False,
                "production_ready": False,
            })
        start_response(*prepared[0])
        return body

    def _handle(self, environ, start_response):
        # The WSGI server/proxy must establish scheme/host without trusting raw
        # X-Forwarded headers. We never derive redirect_uri from the request.
        if not self.enabled:
            return application(environ, start_response)
        path, method = environ.get("PATH_INFO"), environ.get("REQUEST_METHOD")
        routes = {"/oauth/google/start": "POST", self.callback_path: "GET",
                  "/oauth/google/status": "GET"}
        if path not in routes:
            return _response(start_response, "404 Not Found", {"error": "not_found"})
        if method != routes[path]:
            return _response(start_response, "405 Method Not Allowed", {
                "error": "method_not_allowed"}, [("Allow", routes[path])])
        if (environ.get("wsgi.url_scheme") != "https" or
                environ.get("HTTP_HOST") != urlsplit(self.origin).netloc):
            return _response(start_response, "400 Bad Request", {"error": "invalid_origin"})
        try:
            now = _aware(self.clock())
            context = self.resolve_operator(environ)
            if (type(context) is not OperatorContext or now >= context.expires_at or
                    context.calendar_id not in self.preflight.allowed.get(context.clinic_id, ())):
                raise PermissionError("Invalid operator")
        except Exception:
            return _response(start_response, "401 Unauthorized", {"error": "operator_required"})
        query = environ.get("QUERY_STRING", "")
        if path != self.callback_path and query:
            return _response(start_response, "400 Bad Request", {"error": "unexpected_query"})
        if path == "/oauth/google/status":
            return _response(start_response, "200 OK", {
                "http_boundary_configured": True, "google_connected": False,
                "production_ready": False, "calendar_reads": 0, "calendar_writes": 0,
            })
        if path == "/oauth/google/start":
            if (environ.get("HTTP_ORIGIN") != self.origin or
                    environ.get("CONTENT_LENGTH", "0") not in ("", "0") or
                    environ.get("HTTP_TRANSFER_ENCODING") or
                    type(environ.get("HTTP_X_CSRF_TOKEN")) is not str or
                    len(environ["HTTP_X_CSRF_TOKEN"]) > 512 or
                    not secrets.compare_digest(environ["HTTP_X_CSRF_TOKEN"].encode("utf-8"),
                                               context.csrf_token.encode("utf-8"))):
                return _response(start_response, "403 Forbidden", {"error": "start_rejected"})
            try:
                if not self.intents.binding_available(context):
                    return _response(start_response, "409 Conflict", {
                        "error": "enrollment_pending_reconciliation",
                        "google_connected": False,
                    })
                started = self.preflight.begin(
                    clinic_id=context.clinic_id, calendar_id=context.calendar_id,
                    now=now, operator_authorized_upstream=True)
                self.intents.put(_Intent(context, started.state, started.pkce_verifier,
                                         min(started.expires_at, context.expires_at)), now)
            except Exception:
                return _response(start_response, "503 Service Unavailable", {"error": "start_unavailable"})
            return _response(start_response, "303 See Other", {
                "state": "consent_required", "google_connected": False,
            }, [("Location", started.authorization_url)])
        # Never echo callback input or exception text; all stages have fixed codes.
        try:
            parsed = parse_google_callback_query(
                query, identity_profile_enabled=self.identity_profile_enabled)
            intent = self.intents.take(parsed.state, context, now)
        except Exception:
            return _response(start_response, "403 Forbidden", {"error": "callback_rejected"})
        try:
            self.intents.acquire_binding(context)
        except Exception:
            return _response(start_response, "409 Conflict", {
                "error": "enrollment_pending_reconciliation", "google_connected": False,
            })
        try:
            tokens = exchange_google_web_code_pending(
                preflight=self.preflight, client=self.client,
                raw_callback_query=query, expected_state_from_server=intent.state,
                pkce_verifier_from_server=intent.verifier,
                clinic_id=context.clinic_id, calendar_id=context.calendar_id, now=now,
                trusted_operator_approved=True, live_exchange_explicitly_enabled=True,
                flow_factory=self.flow_factory)
        except Exception:
            self.intents.release_binding(context)
            return _response(start_response, "403 Forbidden", {
                "error": "authorization_incomplete", "restart_consent_required": True,
            })
        try:
            # External exchange/verifier work can outlive either authorization.
            # Apply this boundary to both profiles, including legacy read-only.
            deadline = min(intent.expires_at, intent.context.expires_at, context.expires_at)
            verification_now = _aware(self.clock())
            if verification_now >= deadline:
                raise PermissionError("Authorization expired")
            if self.identity_profile_enabled:
                from .google_oauth_identity import IdentityIntent
                from .google_oauth_readonly_preflight import oidc_nonce_for_verifier
                # Exchange I/O can cross seconds or intent/session expiry.
                # Never verify a newly issued ID token against request-start time.
                proof = self.identity_verifier.verify(
                    id_token=tokens.id_token, access_token=tokens.access_token,
                    intent=IdentityIntent(intent.context, oidc_nonce_for_verifier(intent.verifier),
                                          intent.expires_at), context=context, now=verification_now)
                binding = VerifiedAccountBinding(proof.clinic_id, proof.calendar_id, proof.subject)
            else:
                binding = self.verify_account(tokens, context)
            if (type(binding) is not VerifiedAccountBinding or
                    binding.clinic_id != context.clinic_id or
                    binding.calendar_id != context.calendar_id or
                    binding.google_account != context.expected_google_account):
                raise PermissionError("Unverified account")
            # A trusted verifier can also perform slow I/O. Never start storage
            # with authorization that expired while verification was running.
            if _aware(self.clock()) >= deadline:
                raise PermissionError("Authorization expired")
        except Exception:
            self.intents.release_binding(context)
            return _response(start_response, "403 Forbidden", {
                "error": "account_binding_unverified", "google_connected": False,
            })
        try:
            receipt = self.vault.store(tokens, binding)
            if (type(receipt) is not VaultReceipt or receipt.stored is not True or
                    receipt.clinic_id != context.clinic_id or
                    receipt.calendar_id != context.calendar_id):
                raise PermissionError("Storage not acknowledged")
        except Exception:
            # Write might have happened. Do not retry callback or exchange; the
            # operator must reconcile the trusted vault before new enrollment.
            return _response(start_response, "503 Service Unavailable", {
                "error": "storage_outcome_unknown", "reconciliation_required": True,
                "google_connected": False,
            })
        self.intents.release_binding(context)
        return _response(start_response, "200 OK", {
            "oauth_code_exchanged": True, "account_binding_verified": True,
            "token_storage_acknowledged": True, "google_connected": False,
            "production_ready": False, "calendar_reads": 0, "calendar_writes": 0,
        })
