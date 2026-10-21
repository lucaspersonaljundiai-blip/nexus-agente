"""Durable sandbox inbox for *synthetic* signed Meta-like webhooks only.

This exercises persistence, cross-clinic routing, replay detection, and all-or-
nothing batches without storing patient data. It is deliberately INCOMPATIBLE
with real Meta patient messages: only mock.inbound.<32 hex> and type=mock_only,
no sender, text, contact, payload or status is accepted.

Never connect to the real Meta webhook or acknowledge its POST based on this
fixture inbox. The real HTTP preflight remains fail-closed (503) until a
separately reviewed encrypted inbox and authorized consumer exist.
"""
from __future__ import annotations

from contextlib import closing, contextmanager
from datetime import datetime
from hashlib import sha256
import hmac
import json
from pathlib import Path
import re
import sqlite3

from .integration_envelope import inspect_signed_webhook, _reject_duplicate_json_fields

_MOCK_ID = re.compile(r"mock\.inbound\.[0-9a-f]{32}\Z")
_CLINIC = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}\Z")


class MockMetaDurableInbox:
    """One-file, local-only inbox. Never process real data, send or book."""

    def __init__(self, db_path: str | Path, *,
                 app_secret: bytes, clinic_phone_ids: dict[str, str]):
        if not isinstance(app_secret, bytes) or len(app_secret) < 32:
            raise ValueError("Chave de simulação insuficiente")
        if (not isinstance(clinic_phone_ids, dict) or
                not clinic_phone_ids or
                any(not isinstance(k, str) or not _CLINIC.fullmatch(k)
                    for k in clinic_phone_ids)):
            raise ValueError("Clínicas fictícias inválidas")
        # Inspect's route checks are also applied to EVERY received payload.
        if (any(not isinstance(p, str) or not re.fullmatch(r"[0-9]{5,40}", p)
                for p in clinic_phone_ids.values())
                or len(set(clinic_phone_ids.values())) != len(clinic_phone_ids)):
            raise ValueError("Canais fictícios ambíguos")
        self._secret = app_secret
        self._routes = dict(clinic_phone_ids)
        self.path = Path(db_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connection() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS meta_mock_inbox (
                    clinic_id TEXT NOT NULL,
                    item_digest TEXT NOT NULL,
                    content_digest TEXT NOT NULL,
                    received_at TEXT NOT NULL,
                    PRIMARY KEY(clinic_id, item_digest)
                )
            """)

    @contextmanager
    def _connection(self):
        with closing(sqlite3.connect(
                str(self.path), timeout=15, isolation_level=None)) as db:
            db.execute("PRAGMA busy_timeout=15000")
            db.execute("PRAGMA foreign_keys=ON")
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

    def record_signed_mock_batch(self, *, raw: bytes, signature: str,
                                 now: datetime) -> dict:
        """Only save keyed digests from signed synthetic messages.

        Raw bytes MUST pass HMAC check before JSON is decoded. All records
        are checked before any INSERT. Conflicting IDs abort the whole batch.
        """
        if (not isinstance(now, datetime) or now.tzinfo is None or
                now.utcoffset() is None):
            raise ValueError("Horário com fuso obrigatório")
        accepted = inspect_signed_webhook(
            raw, signature, app_secret=self._secret,
            clinic_phone_ids=self._routes)
        try:
            data = json.loads(raw, object_pairs_hook=_reject_duplicate_json_fields)
            if type(data) is not dict or set(data) != {"object", "entry"}:
                raise ValueError("Objeto de simulação inválido")
            items = []
            for entry in data["entry"]:
                if type(entry) is not dict or set(entry) != {"changes"}:
                    raise ValueError("Entrada de simulação inválida")
                for change in entry["changes"]:
                    if type(change) is not dict or set(change) != {"field", "value"}:
                        raise ValueError("Mudança de simulação inválida")
                    value = change["value"]
                    if (type(value) is not dict or
                            set(value) != {"messaging_product", "metadata", "messages"}):
                        raise ValueError("Mensagem do paciente não permitida na simulação")
                    if (type(value["metadata"]) is not dict or
                            set(value["metadata"]) != {"phone_number_id"}):
                        raise ValueError("Metadados inesperados")
                    phone = value["metadata"]["phone_number_id"]
                    if phone != self._routes[accepted["clinic_id"]]:
                        raise PermissionError("Canal não pertence à clínica")
                    messages = value["messages"]
                    if type(messages) is not list or not 1 <= len(messages) <= 40:
                        raise ValueError("Lote de simulação inválido")
                    for msg in messages:
                        if (type(msg) is not dict or set(msg) != {"id", "type"}
                                or msg.get("type") != "mock_only"
                                or type(msg.get("id")) is not str
                                or not _MOCK_ID.fullmatch(msg["id"])):
                            raise ValueError("Somente referência sintética sem conteúdo")
                        items.append(msg["id"])
            if not 1 <= len(items) <= 200 or len(items) != accepted["item_count"]:
                raise ValueError("Contagem de lote incompatível")
            if len(set(items)) != len(items):
                raise ValueError("IDs repetidos no mesmo lote")
        except (KeyError, TypeError, AttributeError, UnicodeError,
                json.JSONDecodeError) as exc:
            raise ValueError("Corpo da simulação inválido") from None

        clinic = accepted["clinic_id"]
        # A Meta-style batch can be re-grouped on retry. Bind receipt content
        # to each STRICTLY SCHEMATIZED synthetic item, not to raw batch bytes,
        # so a known item remains idempotent when a later POST adds other IDs.
        # The HMAC on raw bytes was already validated before parsing.
        item_fingerprints = [
            sha256(("mock-item-v1\0" + clinic + "\0" + item).encode("utf-8")
                   ).hexdigest() for item in items
        ]
        digests = [
            hmac.new(self._secret, (clinic + "\0" + item).encode("utf-8"),
                     "sha256").hexdigest() for item in items
        ]
        inserted = duplicates = 0
        with self._write() as db:
            for item_digest, item_fingerprint in zip(digests, item_fingerprints):
                previous = db.execute("""
                    SELECT content_digest FROM meta_mock_inbox
                    WHERE clinic_id=? AND item_digest=?
                """, (clinic, item_digest)).fetchone()
                if previous:
                    if not hmac.compare_digest(previous[0], item_fingerprint):
                        raise ValueError("ID fictício reutilizado com corpo diferente")
                    duplicates += 1
                else:
                    db.execute("""
                        INSERT INTO meta_mock_inbox VALUES (?, ?, ?, ?)
                    """, (clinic, item_digest, item_fingerprint, now.isoformat()))
                    inserted += 1
        return {
            "clinic_id": clinic, "recorded_mock_items": inserted,
            "duplicate_mock_items": duplicates, "persisted_synthetic_only": True,
            "provider_real_ack_allowed": False,
            "patient_payload_stored": False,
            "provider_calls_made": 0, "messages_sent": 0,
            "bookings_created": 0, "simulation_only": True,
        }

    def mock_counts(self, *, clinic_id: str) -> int:
        if not isinstance(clinic_id, str) or not _CLINIC.fullmatch(clinic_id):
            raise ValueError("Clínica inválida")
        with self._connection() as db:
            return db.execute("""
                SELECT COUNT(*) FROM meta_mock_inbox WHERE clinic_id=?
            """, (clinic_id,)).fetchone()[0]
