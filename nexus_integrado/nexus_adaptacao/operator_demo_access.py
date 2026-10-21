"""Offline operator grants and persistent emergency pause for fictitious NEXUS pilots.

These are signed *sandbox* capability assertions, not an authentication
provider, a replacement for enterprise MFA/OIDC, or production authorization.
Only a separately authenticated backend with secret custody may issue grants.
No real patients, provider calls, appointment changes, invoices or outreach.
"""
from __future__ import annotations

import base64
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
from pathlib import Path
import re
import secrets
import sqlite3

from .five_fronts_preflight import assess_five_fronts_pilot_preflight

_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$")
_TOKEN = re.compile(r"^[A-Za-z0-9_-]+\.[0-9a-f]{64}$")
_ROLES = frozenset({"owner", "manager"})
_ACTIONS = frozenset({"review_demo", "manage_pause"})


def _aware(when: datetime) -> bool:
    return (isinstance(when, datetime) and when.tzinfo is not None
            and when.utcoffset() is not None)


def _secret(secret: bytes) -> bytes:
    if not isinstance(secret, bytes) or len(secret) < 32:
        raise ValueError("Chave de concessões muito curta")
    return secret


def issue_mock_operator_grant(*, clinic_id: str, role: str, action: str,
                              issued_at: datetime, secret: bytes,
                              lifetime_seconds: int = 300) -> str:
    """Mint a fictional operation grant; production must authenticate upstream."""
    secret = _secret(secret)
    if not isinstance(clinic_id, str) or not _ID.fullmatch(clinic_id):
        raise ValueError("Clínica inválida")
    if type(role) is not str or role not in _ROLES:
        raise PermissionError("Papel não autorizado")
    if type(action) is not str or action not in _ACTIONS:
        raise PermissionError("Operação não autorizada")
    if action == "manage_pause" and role != "owner":
        raise PermissionError("Somente proprietário configura a pausa")
    if not _aware(issued_at) or type(lifetime_seconds) is not int or not 1 <= lifetime_seconds <= 900:
        raise ValueError("Prazo de concessão inválido")
    issued = issued_at.astimezone(timezone.utc)
    body = {
        "version": 1, "clinic": clinic_id, "role": role, "action": action,
        "issued": issued.isoformat(),
        "expires": (issued + timedelta(seconds=lifetime_seconds)).isoformat(),
        "nonce": secrets.token_hex(16),
    }
    raw = json.dumps(body, sort_keys=True, separators=(",", ":")).encode()
    payload = base64.urlsafe_b64encode(raw).rstrip(b"=").decode()
    digest = hmac.new(secret, payload.encode("ascii"), hashlib.sha256).hexdigest()
    return payload + "." + digest


def verify_mock_operator_grant(token: str, *, clinic_id: str, action: str,
                               now: datetime, secret: bytes) -> dict:
    """Verify authenticated *claims*, not an actual human login."""
    secret = _secret(secret)
    if (not isinstance(token, str) or len(token) > 2048
            or not _TOKEN.fullmatch(token)):
        raise ValueError("Concessão inválida")
    if not isinstance(clinic_id, str) or not _ID.fullmatch(clinic_id):
        raise ValueError("Clínica inválida")
    if type(action) is not str or action not in _ACTIONS:
        raise PermissionError("Operação inválida")
    if not _aware(now):
        raise ValueError("Relógio inválido")
    payload, sig = token.rsplit(".", 1)
    expected = hmac.new(secret, payload.encode("ascii"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, expected):
        raise PermissionError("Assinatura incorreta")
    try:
        raw = base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4))
        data = json.loads(raw)
        if (type(data) is not dict
                or set(data) != {"version", "clinic", "role", "action",
                                 "issued", "expires", "nonce"}
                or type(data["version"]) is not int or data["version"] != 1
                or data["clinic"] != clinic_id or data["action"] != action
                or type(data["role"]) is not str or data["role"] not in _ROLES
                or type(data["nonce"]) is not str
                or not re.fullmatch(r"[0-9a-f]{32}", data["nonce"])):
            raise PermissionError("Concessão não autorizada")
        if action == "manage_pause" and data["role"] != "owner":
            raise PermissionError("Somente proprietário pode pausar")
        issued = datetime.fromisoformat(data["issued"])
        expires = datetime.fromisoformat(data["expires"])
        if (not _aware(issued) or not _aware(expires)
                or not timedelta(0) < expires - issued <= timedelta(minutes=15)
                or not issued <= now.astimezone(timezone.utc) < expires):
            raise PermissionError("Concessão vencida")
    except (ValueError, TypeError, KeyError, OverflowError, UnicodeDecodeError) as exc:
        raise PermissionError("Concessão inválida") from exc
    return {"clinic_id": clinic_id, "role": data["role"],
            "action": action, "issued_at": issued.astimezone(timezone.utc).isoformat(),
            "mock_grant_only": True,
            "upstream_authentication_verified_here": False}


class OfflineDemoPauseRegistry:
    """Fail-closed, clinic-isolated persistent pause switch for mock demos."""

    def __init__(self, db_path: str | Path):
        self.path = Path(db_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._db() as db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS nexus_demo_pause (
                    clinic_id TEXT PRIMARY KEY,
                    paused INTEGER NOT NULL CHECK(paused IN (0, 1)),
                    changed_at TEXT NOT NULL,
                    revision INTEGER NOT NULL DEFAULT 0
                )
            """)
            # A legacy sandbox database might lack the new revision column.
            cols = {item[1] for item in db.execute("PRAGMA table_info(nexus_demo_pause)")}
            if "revision" not in cols:
                db.execute("ALTER TABLE nexus_demo_pause "
                           "ADD COLUMN revision INTEGER NOT NULL DEFAULT 0")
            db.execute("""
                CREATE TABLE IF NOT EXISTS nexus_demo_pause_grants_used (
                    clinic_id TEXT NOT NULL,
                    grant_digest TEXT NOT NULL,
                    PRIMARY KEY(clinic_id, grant_digest)
                )
            """)
            db.execute("""
                CREATE TABLE IF NOT EXISTS nexus_demo_pause_audit (
                    clinic_id TEXT NOT NULL,
                    revision INTEGER NOT NULL,
                    paused INTEGER NOT NULL CHECK(paused IN (0, 1)),
                    changed_at TEXT NOT NULL,
                    grant_digest TEXT NOT NULL,
                    PRIMARY KEY(clinic_id, revision)
                )
            """)

    @contextmanager
    def _db(self):
        db = sqlite3.connect(str(self.path), timeout=15, isolation_level=None)
        try:
            db.execute("PRAGMA busy_timeout=15000")
            yield db
        finally:
            db.close()

    def change_pause(self, *, clinic_id: str, paused: bool, grant: str,
                     now: datetime, secret: bytes) -> dict:
        if type(paused) is not bool:
            raise ValueError("Estado da pausa inválido")
        claims = verify_mock_operator_grant(
            grant, clinic_id=clinic_id, action="manage_pause",
            now=now, secret=secret)
        # The grant contains a random nonce and the database stores only its
        # digest. A state-changing grant is single-use, including after restart.
        digest = hashlib.sha256(grant.encode("ascii")).hexdigest()
        changed_at = now.astimezone(timezone.utc).isoformat()
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                if db.execute(
                    "SELECT 1 FROM nexus_demo_pause_grants_used "
                    "WHERE clinic_id=? AND grant_digest=?", (clinic_id, digest)
                ).fetchone():
                    raise PermissionError("Concessão administrativa já utilizada")
                previous = db.execute(
                    "SELECT changed_at, revision FROM nexus_demo_pause "
                    "WHERE clinic_id=?", (clinic_id,)
                ).fetchone()
                if previous is not None and claims["issued_at"] < previous[0]:
                    raise PermissionError("Concessão emitida antes da última mudança")
                revision = previous[1] + 1 if previous else 1
                db.execute("INSERT INTO nexus_demo_pause_grants_used VALUES (?,?)",
                           (clinic_id, digest))
                db.execute(
                    "INSERT INTO nexus_demo_pause VALUES (?,?,?,?) "
                    "ON CONFLICT(clinic_id) DO UPDATE SET "
                    "paused=excluded.paused, changed_at=excluded.changed_at, "
                    "revision=excluded.revision",
                    (clinic_id, int(paused), changed_at, revision))
                db.execute(
                    "INSERT INTO nexus_demo_pause_audit VALUES (?,?,?,?,?)",
                    (clinic_id, revision, int(paused), changed_at, digest))
                db.commit()
            except Exception:
                db.rollback()
                raise
        return {
            "clinic_id": clinic_id, "paused": paused, "revision": revision,
            "changed_locally": True, "one_time_management_grant_consumed": True,
            "production_controls_modified": False, "external_calls_made": 0,
        }

    def require_active(self, *, clinic_id: str, grant: str,
                       now: datetime, secret: bytes) -> dict:
        claims = verify_mock_operator_grant(
            grant, clinic_id=clinic_id, action="review_demo",
            now=now, secret=secret)
        with self._db() as db:
            row = db.execute(
                "SELECT paused, revision FROM nexus_demo_pause WHERE clinic_id=?",
                (clinic_id,)).fetchone()
        # Unregistered clinics are paused by default (fail-closed).
        if row is None or row[0] != 0:
            raise PermissionError("Demonstração pausada ou não habilitada")
        return {
            "clinic_id": clinic_id, "role": claims["role"],
            "operator_claims_signed": True,
            "login_or_identity_provider_verified_here": False,
            "emergency_paused": False,
            "pause_revision": row[1],
            "allowed_action": "review_demo",
        }


def guarded_fictional_preflight(*, operator_grant: str,
                                registry: OfflineDemoPauseRegistry,
                                grant_secret: bytes, **preflight_args) -> dict:
    """Explicit guard to use in a future *sandbox* endpoint, never production.

    Original preflight remains an internal pure simulation; callers of any
    external endpoint must call this guard, not the pure function directly.
    """
    if not isinstance(registry, OfflineDemoPauseRegistry):
        raise TypeError("Registro de pausa obrigatório")
    clinic_id = preflight_args.get("clinic_id")
    now = preflight_args.get("now")
    checks = registry.require_active(clinic_id=clinic_id, grant=operator_grant,
                                     now=now, secret=grant_secret)
    result = assess_five_fronts_pilot_preflight(**preflight_args)
    # The read-only demo must not return a stale "allowed" result if an
    # emergency stop or even a stop-and-resume happened during evaluation.
    after = registry.require_active(
        clinic_id=clinic_id, grant=operator_grant, now=now,
        secret=grant_secret)
    if after["pause_revision"] != checks["pause_revision"]:
        raise PermissionError("Estado de emergência mudou durante a avaliação")
    result["operator_access"] = checks
    result["security_screen"]["operator_identity_verified"] = False
    result["real_pilot_authorized"] = False
    return result
