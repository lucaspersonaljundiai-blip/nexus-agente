"""PostgreSQL OAuth storage boundary; NOT wired to a deployed application.

No connection/key discovery, key creation, migration or provider call on import.
Caller supplies a fresh exclusive DBAPI connection (autocommit=False) per call,
with TLS, bounded connection/statement/lock timeouts, and least-privilege role.
SCHEMA_SQL is review material only. Apply separately with explicit approval.
Keys require an independently approved secret manager; never keep them in DB.
The stable HMAC index key must be independent of encryption keys. Preserve the
index key across restarts; rotating it needs a reviewed migration. Retain old
encryption keys in the provider keyring while their records remain readable.
Connection/pool/proxy logging must redact SQL parameters and all OAuth queries.
No production identity or Google verification is supplied by this module.
"""
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from hashlib import sha256
import json
import hmac
import os

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .google_oauth_backend_http import (
    OperatorContext, VerifiedAccountBinding, VaultReceipt, _Intent, _aware,
)
from .google_oauth_official_exchange import PendingClinicGoogleTokens

SCHEMA_SQL = """
CREATE SCHEMA nexus_oauth_v1;
CREATE TABLE nexus_oauth_v1.intents (
 state_hash BYTEA PRIMARY KEY CHECK (octet_length(state_hash)=32),
 context_hash BYTEA NOT NULL CHECK (octet_length(context_hash)=32),
 expires_at TIMESTAMPTZ NOT NULL, key_id TEXT NOT NULL,
 nonce BYTEA NOT NULL CHECK (octet_length(nonce)=12), ciphertext BYTEA NOT NULL
);
CREATE TABLE nexus_oauth_v1.preflight (
 state_hash BYTEA PRIMARY KEY CHECK (octet_length(state_hash)=32),
 claims_hash BYTEA NOT NULL CHECK (octet_length(claims_hash)=32),
 expires_at TIMESTAMPTZ NOT NULL
);
CREATE INDEX intents_expiry ON nexus_oauth_v1.intents(expires_at);
CREATE TABLE nexus_oauth_v1.enrollment_locks (
 binding_hash BYTEA PRIMARY KEY CHECK (octet_length(binding_hash)=32),
 owner_hash BYTEA NOT NULL CHECK (octet_length(owner_hash)=32),
 created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE nexus_oauth_v1.tokens (
 binding_hash BYTEA PRIMARY KEY CHECK (octet_length(binding_hash)=32),
 key_id TEXT NOT NULL, nonce BYTEA NOT NULL CHECK (octet_length(nonce)=12),
 ciphertext BYTEA NOT NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
"""
_SCOPE = "https://www.googleapis.com/auth/calendar.events.readonly"


def _json(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _digest(key, purpose, value):
    return hmac.digest(key, _json(["nexus-oauth-index-v1", purpose, value]), "sha256")


def _binding(context, key):
    account = (context.expected_google_account if type(context) is OperatorContext
               else context.google_account)
    return _digest(key, "binding", [context.clinic_id, context.calendar_id, account])


def _owner(context, key):
    return _digest(key, "owner", [context.session_id, context.operator_id, context.clinic_id,
                    context.calendar_id, context.expected_google_account])


class EnvelopeCipher:
    """Standard AES-256-GCM, random 96-bit nonce and context-bound AAD.

    Provider has active()->(key_id, bytes), get(key_id)->bytes. Provider must
    enforce key custody/lifecycle/usage limits and reject unknown/retired keys.
    No production key or provider is configured here; rotation is NOT automatic.
    """
    def __init__(self, provider):
        if not callable(getattr(provider, "active", None)) or not callable(getattr(provider, "get", None)):
            raise ValueError("Explicit key provider required")
        self._provider = provider

    @staticmethod
    def _key(key_id, key):
        if (type(key_id) is not str or not key_id.isascii() or
                not 1 <= len(key_id) <= 128 or type(key) is not bytes or len(key) != 32):
            raise ValueError("Invalid encryption configuration")
        return key

    def seal(self, purpose, locator, plaintext):
        try:
            key_id, key = self._provider.active()
            aes = AESGCM(self._key(key_id, key))
            nonce = os.urandom(12)
            aad = _json(["nexus-oauth-v1", purpose, locator.hex(), key_id])
            return key_id, nonce, aes.encrypt(nonce, plaintext, aad)
        except Exception:
            raise RuntimeError("Encryption unavailable") from None

    def open(self, purpose, locator, envelope):
        try:
            key_id, nonce, ciphertext = envelope
            key = self._key(key_id, self._provider.get(key_id))
            aad = _json(["nexus-oauth-v1", purpose, locator.hex(), key_id])
            return AESGCM(key).decrypt(bytes(nonce), bytes(ciphertext), aad)
        except Exception:
            raise RuntimeError("Encrypted record unavailable") from None

    def __repr__(self):
        return "EnvelopeCipher(<injected provider>)"


@dataclass(frozen=True, repr=False)
class StoredGoogleReadCredential:
    """Access-only vault snapshot, NOT a grant or durable authorization.

    The host must independently authorize each use, check current revocation,
    clinic/professional/unit bindings and pause state. No refresh or activation
    capability is exposed. Never serialize this sensitive memory-only object.
    """
    clinic_id: str
    calendar_id: str
    google_account: str = field(repr=False)
    access_token: str = field(repr=False, compare=False)
    expires_at: datetime
    granted_scopes: tuple[str, ...]
    read_envelope_ref: str | None = field(default=None, repr=False)

    def __repr__(self):
        return "StoredGoogleReadCredential(<redacted>, authorization_granted=False)"


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate stored field")
        result[key] = value
    return result


class PostgresOAuthStorage:
    """Implements both HTTP intent-store and vault interfaces.

    Claim commits BEFORE decrypt/expiry checks, so malformed/expired claims burn.
    No automatic retries: a commit exception is an unknown outcome. Enrollment
    locks have no TTL/unlock API; process crashes require privileged reconciliation.
    Owner is a session/context fingerprint, not an independent fencing token;
    only the trusted HTTP orchestrator may call release after its own acquisition.
    Tokens are insert-only, preventing silent replacement of an existing grant.
    Access-only snapshot reads never activate a grant: receipt proves storage
    only, not connection.
    Pass this instance as state_store to GoogleOAuthReadOnlyPreflight to avoid
    its legacy SQLite path. Neither constructor applies schema or connects.
    """
    def __init__(self, connect, cipher, *, clock, index_key, identity_profile_enabled=False):
        if type(identity_profile_enabled) is not bool:
            raise ValueError("Explicit vault scope profile required")
        self.identity_profile_enabled = identity_profile_enabled
        if not callable(connect) or not callable(clock) or type(cipher) is not EnvelopeCipher:
            raise ValueError("Explicit storage dependencies required")
        if type(index_key) is not bytes or len(index_key) != 32:
            raise ValueError("Independent stable index key required")
        self._index_key = index_key
        self._connect, self._cipher, self._clock = connect, cipher, clock

    def _binding(self, context):
        return _binding(context, self._index_key)

    def _owner(self, context):
        return _owner(context, self._index_key)

    @contextmanager
    def _tx(self):
        connection = cursor = None
        try:
            connection = self._connect()
            if getattr(connection, "autocommit", None) is not False:
                raise RuntimeError("Transactional connection required")
            cursor = connection.cursor()
            yield cursor
            connection.commit()
        except Exception:
            if connection is not None:
                try:
                    connection.rollback()
                except Exception:
                    pass
            raise RuntimeError("OAuth storage unavailable; outcome may require reconciliation") from None
        finally:
            for resource in (cursor, connection):
                if resource is not None:
                    try:
                        resource.close()
                    except Exception:
                        pass

    def _preflight_claims(self, verifier_hash, clinic_id, calendar_id, client_id, redirect_uri):
        return _digest(self._index_key, "preflight-claims",
                       [verifier_hash, clinic_id, calendar_id, client_id, redirect_uri])

    def issue_preflight(self, *, state_hash, verifier_hash, clinic_id, calendar_id,
                        client_id, redirect_uri, expires_at):
        claims = self._preflight_claims(verifier_hash, clinic_id, calendar_id, client_id, redirect_uri)
        with self._tx() as cur:
            cur.execute("INSERT INTO nexus_oauth_v1.preflight (state_hash,claims_hash,expires_at) VALUES (%s,%s,%s)",
                        (bytes.fromhex(state_hash), claims, _aware(expires_at)))

    def consume_preflight(self, *, state_hash, verifier_hash, clinic_id, calendar_id,
                          client_id, redirect_uri, now):
        claims = self._preflight_claims(verifier_hash, clinic_id, calendar_id, client_id, redirect_uri)
        with self._tx() as cur:
            cur.execute("DELETE FROM nexus_oauth_v1.preflight WHERE state_hash=%s AND claims_hash=%s RETURNING expires_at",
                        (bytes.fromhex(state_hash), claims))
            consumed = cur.fetchone()
        if consumed is None or _aware(now) >= _aware(consumed[0]):
            raise PermissionError("Consent unavailable or previously consumed")
        return True

    def put(self, intent, now):
        _aware(now)
        if type(intent) is not _Intent or intent.expires_at <= now:
            raise ValueError("Invalid intent")
        data = asdict(intent)
        data["context"]["expires_at"] = intent.context.expires_at.isoformat()
        data["expires_at"] = intent.expires_at.isoformat()
        state_hash = sha256(intent.state.encode("ascii")).digest()
        envelope = self._cipher.seal("intent", state_hash + self._owner(intent.context), _json(data))
        with self._tx() as cur:
            cur.execute("DELETE FROM nexus_oauth_v1.intents WHERE expires_at <= %s", (now,))
            cur.execute("INSERT INTO nexus_oauth_v1.intents (state_hash,context_hash,expires_at,key_id,nonce,ciphertext) VALUES (%s,%s,%s,%s,%s,%s)",
                        (state_hash, self._owner(intent.context), intent.expires_at, *envelope))

    def take(self, state, context, now):
        _aware(now)
        state_hash = sha256(state.encode("ascii")).digest()
        with self._tx() as cur:
            cur.execute("DELETE FROM nexus_oauth_v1.intents WHERE state_hash=%s AND context_hash=%s RETURNING key_id,nonce,ciphertext", (state_hash, self._owner(context)))
            row = cur.fetchone()
        if row is None:
            raise PermissionError("Intent unavailable")
        try:
            data = json.loads(self._cipher.open("intent", state_hash + self._owner(context), row))
            data["context"]["expires_at"] = datetime.fromisoformat(data["context"]["expires_at"])
            intent = _Intent(OperatorContext(**data["context"]), data["state"], data["verifier"], datetime.fromisoformat(data["expires_at"]))
            if (self._owner(intent.context) != self._owner(context) or intent.state != state or
                    now >= _aware(intent.expires_at) or now >= context.expires_at):
                raise ValueError("Invalid intent")
            return intent
        except Exception:
            raise PermissionError("Intent unavailable") from None

    def binding_available(self, context):
        with self._tx() as cur:
            cur.execute("SELECT 1 FROM nexus_oauth_v1.enrollment_locks WHERE binding_hash=%s", (self._binding(context),))
            return cur.fetchone() is None

    def acquire_binding(self, context):
        with self._tx() as cur:
            cur.execute("INSERT INTO nexus_oauth_v1.enrollment_locks (binding_hash,owner_hash) VALUES (%s,%s) ON CONFLICT DO NOTHING RETURNING binding_hash", (self._binding(context), self._owner(context)))
            acquired = cur.fetchone() is not None
        if not acquired:
            raise PermissionError("Enrollment requires reconciliation")

    def release_binding(self, context):
        with self._tx() as cur:
            cur.execute("DELETE FROM nexus_oauth_v1.enrollment_locks WHERE binding_hash=%s AND owner_hash=%s", (self._binding(context), self._owner(context)))

    def store(self, tokens, binding):
        now = _aware(self._clock())
        if (type(tokens) is not PendingClinicGoogleTokens or
                type(binding) is not VerifiedAccountBinding or
                tokens.clinic_id != binding.clinic_id or tokens.calendar_id != binding.calendar_id or
                not binding.google_account or tokens.granted_scopes != (
                    (_SCOPE, "openid") if self.identity_profile_enabled else (_SCOPE,)) or
                _aware(tokens.expires_at) <= now or
                any(type(t) is not str or not 1 <= len(t) <= 16384 or not t.isprintable()
                    for t in (tokens.access_token, tokens.refresh_token))):
            raise PermissionError("Token binding rejected")
        locator = self._binding(binding)
        # Explicit storage schema: never persist transient ID token or future
        # dataclass fields automatically. Identity was checked by trusted host.
        data = {"clinic_id": tokens.clinic_id, "calendar_id": tokens.calendar_id,
                "access_token": tokens.access_token, "refresh_token": tokens.refresh_token,
                "expires_at": tokens.expires_at.isoformat(),
                "granted_scopes": tokens.granted_scopes,
                "google_account": binding.google_account}
        envelope = self._cipher.seal("tokens", locator, _json(data))
        with self._tx() as cur:
            cur.execute("INSERT INTO nexus_oauth_v1.tokens (binding_hash,key_id,nonce,ciphertext) VALUES (%s,%s,%s,%s) ON CONFLICT DO NOTHING RETURNING binding_hash", (locator, *envelope))
            stored = cur.fetchone() is not None
        if not stored:
            raise PermissionError("Existing grant requires reconciliation")
        return VaultReceipt(binding.clinic_id, binding.calendar_id, True)

    def load_read_credential(self, binding):
        """Access-only exact binding snapshot; never authorization or activation."""
        return self._load_read_credential(binding)

    def _load_read_credential(self, binding, *, expected_principal=None):
        """Read an exact trusted binding without writes, refresh or activation.

        The single SELECT observes token/lock state at one database snapshot.
        A later enrollment/revocation can invalidate it immediately; this method
        is NOT a lease and does not authorize a provider request. The trusted
        host must revalidate current authorization at the eventual read boundary.
        No cache, retry, HTTP input adapter or grant issuer is provided.
        """
        try:
            before = _aware(self._clock())
            if (type(binding) is not VerifiedAccountBinding or
                    any(type(value) is not str or not 1 <= len(value) <= 512
                        or any(ord(c) < 33 or ord(c) == 127 for c in value)
                        for value in (binding.clinic_id, binding.calendar_id,
                                      binding.google_account))):
                raise ValueError()
            locator = self._binding(binding)
            with self._tx() as cur:
                if expected_principal is not None:
                    from .google_service_delegation_pg import _principal
                    from .google_service_read_credential import _check_source_read_custody
                    if _principal(cur) != expected_principal:raise ValueError()
                    _check_source_read_custody(cur,expected_principal,'vault')
                cur.execute(
                    "SELECT t.key_id,t.nonce,t.ciphertext FROM nexus_oauth_v1.tokens t "
                    "WHERE t.binding_hash=%s AND NOT EXISTS "
                    "(SELECT 1 FROM nexus_oauth_v1.enrollment_locks l "
                    "WHERE l.binding_hash=t.binding_hash)", (locator,))
                row = cur.fetchone()
                if expected_principal is not None:
                    _check_source_read_custody(cur,expected_principal,'vault')
                    if _principal(cur) != expected_principal:raise ValueError()
            if row is None:
                raise ValueError()
            plaintext = self._cipher.open("tokens", locator, row)
            if type(plaintext) is not bytes or len(plaintext) > 65536:
                raise ValueError()
            data = json.loads(plaintext, object_pairs_hook=_unique_object)
            required = {"clinic_id", "calendar_id", "google_account", "access_token",
                        "refresh_token", "expires_at", "granted_scopes"}
            if type(data) is not dict or set(data) != required:
                raise ValueError()
            if any(type(data[key]) is not str or data[key] != getattr(binding, key)
                   for key in ("clinic_id", "calendar_id", "google_account")):
                raise ValueError()
            expected = [_SCOPE, "openid"] if self.identity_profile_enabled else [_SCOPE]
            if type(data["granted_scopes"]) is not list or data["granted_scopes"] != expected:
                raise ValueError()
            if any(type(data[key]) is not str or not 32 <= len(data[key]) <= 4096
                   or any(not 33 <= ord(c) <= 126 for c in data[key])
                   for key in ("access_token", "refresh_token")):
                raise ValueError()
            if type(data["expires_at"]) is not str:
                raise ValueError()
            expiry = _aware(datetime.fromisoformat(data["expires_at"]))
            now = _aware(self._clock())
            if now < before or now + timedelta(minutes=2) >= expiry:
                raise ValueError()
            return StoredGoogleReadCredential(
                binding.clinic_id, binding.calendar_id, binding.google_account,
                data["access_token"], expiry, tuple(data["granted_scopes"]),
                _digest(self._index_key, "calendar-read-envelope-reference-v1",
                    [locator.hex(), row[0], bytes(row[1]).hex(), bytes(row[2]).hex()]).hex())
        except Exception:
            # Storage/decryption/provider exceptions can contain secret material.
            raise PermissionError("Stored Google read credential unavailable") from None

    def __repr__(self):
        return "PostgresOAuthStorage(<injected dependencies>, not_activated=True)"
