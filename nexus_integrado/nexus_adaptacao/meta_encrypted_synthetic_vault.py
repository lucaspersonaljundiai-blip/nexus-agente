"""AES-256-GCM encrypted storage exercise for SYNTHETIC NEXUS messages.

STRICTLY OFFLINE: accepts only predeclared fixture labels (not patient text).
Does not receive Meta webhooks, persist real identifiers, hold credentials,
send replies, book appointments, or claim production readiness.

A real inbox requires a KMS, enforced operator/worker authorization, key
rotation and revocation, backup/restore, retention, full encrypted payload
model, consent and an audited provider ingress. Never pass user messages to
this fixture vault or infer permission from a boolean / return code.

Keys are supplied exclusively by the caller and never written to the DB.
The application must never store an actual key in a Git repository.
"""
from __future__ import annotations

from contextlib import contextmanager, closing
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from hmac import new as hmac_new, compare_digest
from pathlib import Path
from types import MappingProxyType
import re
import secrets
import sqlite3

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

_CLINIC = re.compile(r"[a-z0-9][a-z0-9-]{0,79}\Z")
_MOCK_REF = re.compile(r"mock\.inbound\.[0-9a-f]{32}\Z")
_KEY_ID = re.compile(r"v[1-9][0-9]{0,5}\Z")
_LABELS = frozenset((
    b"MOCK_ONLY:appointment_request",
    b"MOCK_ONLY:reschedule_request",
    b"MOCK_ONLY:cancel_request",
    b"MOCK_ONLY:availability_question",
))
_NONCE_SIZE = 12
_AAD_VERSION = b"nexus-fixture-aesgcm-v1"


def _identity(clinic: object, ref: object):
    if type(clinic) is not str or not _CLINIC.fullmatch(clinic):
        raise ValueError("Clínica fictícia inválida")
    if type(ref) is not str or not _MOCK_REF.fullmatch(ref):
        raise ValueError("Apenas referência fictícia permitida")


def _utc(now: datetime) -> datetime:
    if (type(now) is not datetime or now.tzinfo is None
            or now.utcoffset() is None):
        raise ValueError("Data com fuso obrigatório")
    return now.astimezone(timezone.utc)


@dataclass(frozen=True)
class FictionalClinicKeySet:
    """Immutable, in-memory test keyset; repr never prints secret bytes."""
    current_key_id: str
    keys: dict[str, bytes] = field(repr=False)

    def __post_init__(self):
        if (type(self.current_key_id) is not str
                or not _KEY_ID.fullmatch(self.current_key_id)
                or type(self.keys) is not dict or not self.keys
                or self.current_key_id not in self.keys
                or any(type(k) is not str or not _KEY_ID.fullmatch(k)
                       or type(v) is not bytes or len(v) != 32
                       for k, v in self.keys.items())
                or len(set(self.keys.values())) != len(self.keys)):
            raise ValueError("Chaves de teste inválidas")
        object.__setattr__(self, "keys", MappingProxyType(dict(self.keys)))

    def __repr__(self):
        return (f"FictionalClinicKeySet(current_key_id="
                f"{self.current_key_id!r}, keys=<redacted>)")


class EncryptedSyntheticInboxVault:
    """Durable ciphertext-only fixture records, separate from live inbox.

    The stable index HMAC key is different from per-clinic encryption keys,
    which permits encryption-key rotation without changing dedup identity.
    DB files still reveal clinic IDs, timestamps and item counts; this class
    does NOT satisfy a real-world pseudonymization/LGPD assessment.
    """

    def __init__(self, db_path: str | Path, *, index_key: bytes,
                 keysets_by_clinic: dict[str, FictionalClinicKeySet]):
        if type(index_key) is not bytes or len(index_key) != 32:
            raise ValueError("Chave de índice fictício inválida")
        if (type(keysets_by_clinic) is not dict or not keysets_by_clinic
                or any(type(clinic) is not str
                       or not _CLINIC.fullmatch(clinic)
                       or type(keyset) is not FictionalClinicKeySet
                       for clinic, keyset in keysets_by_clinic.items())):
            raise ValueError("Clínicas de simulação inválidas")
        self._index_key = index_key
        self._keysets = MappingProxyType(dict(keysets_by_clinic))
        self.path = Path(db_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connection() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS encrypted_synthetic_inbox (
                    clinic_id TEXT NOT NULL,
                    reference_digest TEXT NOT NULL,
                    key_id TEXT NOT NULL,
                    nonce BLOB NOT NULL,
                    ciphertext BLOB NOT NULL,
                    created_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    PRIMARY KEY(clinic_id, reference_digest)
                );
                CREATE INDEX IF NOT EXISTS idx_synthetic_expiry
                    ON encrypted_synthetic_inbox(expires_at);
            """)

    @contextmanager
    def _connection(self):
        with closing(sqlite3.connect(
                str(self.path), timeout=15, isolation_level=None)) as db:
            db.execute("PRAGMA busy_timeout=15000")
            # Reduce SQLite deleted-page remnants. Not a secure-erase
            # guarantee: backups, WAL, replicas and snapshots remain separate.
            db.execute("PRAGMA secure_delete=ON")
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

    def _digest(self, clinic_id: str, reference: str) -> str:
        return hmac_new(
            self._index_key,
            b"synthetic-index-v1\0" + clinic_id.encode("ascii")
            + b"\0" + reference.encode("ascii"), sha256
        ).hexdigest()

    @staticmethod
    def _aad(clinic: str, digest: str, key_id: str) -> bytes:
        return b"\0".join((
            _AAD_VERSION, clinic.encode("ascii"), digest.encode("ascii"),
            key_id.encode("ascii"),
        ))

    def _keyset(self, clinic_id: str) -> FictionalClinicKeySet:
        if clinic_id not in self._keysets:
            raise PermissionError("Clínica não configurada")
        return self._keysets[clinic_id]

    def put_mock(self, *, clinic_id: str, reference: str,
                 label: bytes, now: datetime,
                 lifetime_days: int = 1) -> dict:
        """Authenticate ciphertext against clinic, reference and key-version.

        An exact repeat is idempotent. Different content under same mock ref is
        rejected, never overwritten; expired references also cannot be reused.
        """
        _identity(clinic_id, reference)
        if type(label) is not bytes or label not in _LABELS:
            raise PermissionError("Somente categorias fictícias fixas")
        instant = _utc(now)
        if type(lifetime_days) is not int or not 1 <= lifetime_days <= 7:
            raise ValueError("Retenção de simulação inválida")
        keys = self._keyset(clinic_id)
        digest = self._digest(clinic_id, reference)
        active_id = keys.current_key_id
        expires = instant + timedelta(days=lifetime_days)
        with self._write() as db:
            row = db.execute("""
                SELECT key_id, nonce, ciphertext, expires_at
                FROM encrypted_synthetic_inbox
                WHERE clinic_id=? AND reference_digest=?
            """, (clinic_id, digest)).fetchone()
            if row:
                old_id, nonce, ciphertext, deadline = row
                prior_key = keys.keys.get(old_id)
                if prior_key is None:
                    raise PermissionError("Chave histórica indisponível")
                try:
                    prior = AESGCM(prior_key).decrypt(
                        nonce, ciphertext, self._aad(clinic_id, digest, old_id))
                except (InvalidTag, ValueError) as exc:
                    raise PermissionError("Registro criptografado corrompido") from exc
                if not compare_digest(prior, label):
                    raise ValueError("Repetição com conteúdo incompatível")
                return {
                    "stored": False, "duplicate": True,
                    "expired": instant >= datetime.fromisoformat(deadline),
                    "encrypted": True, "provider_calls": 0,
                    "simulation_only": True,
                }

            nonce = secrets.token_bytes(_NONCE_SIZE)
            ciphertext = AESGCM(keys.keys[active_id]).encrypt(
                nonce, label, self._aad(clinic_id, digest, active_id))
            db.execute("""
                INSERT INTO encrypted_synthetic_inbox
                    (clinic_id,reference_digest,key_id,nonce,ciphertext,
                     created_at,expires_at)
                VALUES (?,?,?,?,?,?,?)
            """, (clinic_id, digest, active_id, nonce, ciphertext,
                  instant.isoformat(), expires.isoformat()))
        return {"stored": True, "duplicate": False,
                "encrypted": True, "provider_calls": 0,
                "simulation_only": True}

    def read_mock(self, *, clinic_id: str, reference: str, now: datetime) -> bytes:
        """Offline authorized-test harness only; NOT tenant authentication."""
        _identity(clinic_id, reference)
        instant = _utc(now)
        keys = self._keyset(clinic_id)
        digest = self._digest(clinic_id, reference)
        with self._connection() as db:
            row = db.execute("""
                SELECT key_id,nonce,ciphertext,expires_at
                FROM encrypted_synthetic_inbox
                WHERE clinic_id=? AND reference_digest=?
            """, (clinic_id, digest)).fetchone()
        if row is None:
            raise LookupError("Registro fictício não encontrado")
        key_id, nonce, ciphertext, deadline = row
        if instant >= datetime.fromisoformat(deadline):
            raise PermissionError("Registro de teste expirado")
        key = keys.keys.get(key_id)
        if key is None:
            raise PermissionError("Chave histórica indisponível")
        try:
            label = AESGCM(key).decrypt(
                nonce, ciphertext, self._aad(clinic_id, digest, key_id))
        except (InvalidTag, ValueError) as exc:
            raise PermissionError("Integridade criptográfica inválida") from exc
        if label not in _LABELS:
            raise PermissionError("Dados não fictícios detectados")
        return label

    def count_mock(self, *, clinic_id: str) -> int:
        if type(clinic_id) is not str or not _CLINIC.fullmatch(clinic_id):
            raise ValueError("Clínica fictícia inválida")
        self._keyset(clinic_id)
        with self._connection() as db:
            return db.execute("""
                SELECT COUNT(*) FROM encrypted_synthetic_inbox
                WHERE clinic_id=?
            """, (clinic_id,)).fetchone()[0]


    def purge_expired_mock(self, *, clinic_id: str, now: datetime,
                           max_items: int = 100,
                           operator_authorized_upstream: bool) -> dict:
        """Delete expired fixture ciphertext for one explicitly scoped clinic.

        Caller bool is a TEST attestation, not authentication. Production must
        independently verify identity/legal retention, review backup policies,
        perform reliable auditing and handle WAL/snapshot deletion.
        """
        if operator_authorized_upstream is not True:
            raise PermissionError("Revisão do operador obrigatória")
        if type(clinic_id) is not str or not _CLINIC.fullmatch(clinic_id):
            raise ValueError("Clínica fictícia inválida")
        self._keyset(clinic_id)
        instant = _utc(now)
        if type(max_items) is not int or not 1 <= max_items <= 500:
            raise ValueError("Limite de expurgo inválido")
        with self._write() as db:
            rows = db.execute("""
                SELECT reference_digest
                FROM encrypted_synthetic_inbox
                WHERE clinic_id=? AND expires_at<=?
                ORDER BY expires_at, reference_digest LIMIT ?
            """, (clinic_id, instant.isoformat(), max_items)).fetchall()
            for (digest,) in rows:
                db.execute("""
                    DELETE FROM encrypted_synthetic_inbox
                    WHERE clinic_id=? AND reference_digest=? AND expires_at<=?
                """, (clinic_id, digest, instant.isoformat()))
            outstanding = db.execute("""
                SELECT COUNT(*) FROM encrypted_synthetic_inbox
                WHERE clinic_id=? AND expires_at<=?
            """, (clinic_id, instant.isoformat())).fetchone()[0]
        return {"deleted_fictional_items": len(rows),
                "expired_fictional_items_remaining": outstanding,
                "other_clinics_unchanged": True,
                "backup_and_wal_erasure_not_guaranteed": True,
                "provider_calls": 0, "simulation_only": True}
