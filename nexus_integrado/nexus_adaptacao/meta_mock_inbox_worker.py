"""OFFLINE NEXUS synthetic Meta inbox worker: durable leasing and fencing.

Consumes ONLY digests previously persisted by MockMetaDurableInbox. The mock
worker does not read/store message bodies, phone numbers, patient IDs, medical
details, or call Meta. "done" means a synthetic item was checked by a fake
worker; it does not imply a WhatsApp reply, business processing, or provider ACK.

Never connect this to a live webhook. Real operations require an encrypted
inbox, verified consumer identities, retention, queue metrics/alerts, recovery,
patient consent, tenant isolation and authenticated service-to-service calls.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from hmac import compare_digest
import re
import secrets

from .meta_mock_durable_inbox import MockMetaDurableInbox

_CLINIC = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}\Z")
_DIGEST = re.compile(r"[0-9a-f]{64}\Z")


def _check_time(now: datetime) -> datetime:
    if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("Horário com fuso obrigatório")
    return now.astimezone(timezone.utc)


def _check_clinic(clinic: str) -> str:
    if type(clinic) is not str or not _CLINIC.fullmatch(clinic):
        raise ValueError("Clínica inválida")
    return clinic


@dataclass(frozen=True)
class SyntheticWorkLease:
    clinic_id: str
    item_digest: str
    generation: int
    expires_at: datetime
    secret: str = field(repr=False)

    def __repr__(self):
        return (f"SyntheticWorkLease(clinic_id={self.clinic_id!r}, "
                f"item_digest=<redacted>, generation={self.generation}, "
                f"expires_at={self.expires_at!r}, secret=<redacted>)")


class SyntheticMetaInboxWorker:
    """Local SQLite one-consumer-per-item lease and commit, no business acts."""

    def __init__(self, inbox: MockMetaDurableInbox):
        if type(inbox) is not MockMetaDurableInbox:
            raise TypeError("Inbox de simulação obrigatório")
        self.inbox = inbox
        with self.inbox._connection() as db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS meta_mock_work_items (
                    clinic_id TEXT NOT NULL,
                    item_digest TEXT NOT NULL,
                    state TEXT NOT NULL CHECK(state IN ('claimed','done')),
                    generation INTEGER NOT NULL CHECK(generation > 0),
                    lease_secret_hash TEXT NOT NULL,
                    lease_expires TEXT NOT NULL,
                    completed_at TEXT,
                    PRIMARY KEY (clinic_id, item_digest),
                    FOREIGN KEY(clinic_id,item_digest)
                        REFERENCES meta_mock_inbox(clinic_id,item_digest)
                )
            """)

    def claim_next(self, *, clinic_id: str, now: datetime,
                   lease_seconds: int = 60) -> SyntheticWorkLease | None:
        clinic = _check_clinic(clinic_id)
        instant = _check_time(now)
        if type(lease_seconds) is not int or not 10 <= lease_seconds <= 300:
            raise ValueError("Duração da reserva inválida")
        if clinic not in self.inbox._routes:
            raise PermissionError("Clínica não configurada")
        with self.inbox._write() as db:
            db.execute("PRAGMA foreign_keys=ON")
            rows = db.execute("""
                SELECT i.item_digest, w.state, w.generation, w.lease_expires
                FROM meta_mock_inbox i LEFT JOIN meta_mock_work_items w
                  ON i.clinic_id=w.clinic_id AND i.item_digest=w.item_digest
                WHERE i.clinic_id=?
                ORDER BY i.received_at, i.item_digest
            """, (clinic,)).fetchall()
            for item_digest, status, generation, deadline in rows:
                if (status == "done" or
                        (status == "claimed" and
                         datetime.fromisoformat(deadline) > instant)):
                    continue
                if type(item_digest) is not str or not _DIGEST.fullmatch(item_digest):
                    raise ValueError("Referência de item inválida")
                next_generation = 1 if generation is None else generation + 1
                secret = secrets.token_urlsafe(32)
                expiration = instant + timedelta(seconds=lease_seconds)
                db.execute("""
                    INSERT INTO meta_mock_work_items
                        (clinic_id,item_digest,state,generation,
                         lease_secret_hash,lease_expires,completed_at)
                    VALUES (?,?,'claimed',?,?,?,NULL)
                    ON CONFLICT(clinic_id,item_digest) DO UPDATE SET
                        state='claimed',generation=excluded.generation,
                        lease_secret_hash=excluded.lease_secret_hash,
                        lease_expires=excluded.lease_expires,
                        completed_at=NULL
                """, (clinic,item_digest,next_generation,
                      sha256(secret.encode()).hexdigest(),expiration.isoformat()))
                return SyntheticWorkLease(clinic, item_digest,
                                          next_generation, expiration, secret)
        return None

    def finish_mock(self, *, lease: SyntheticWorkLease, now: datetime) -> dict:
        instant = _check_time(now)
        if type(lease) is not SyntheticWorkLease:
            raise TypeError("Reserva fictícia obrigatória")
        _check_clinic(lease.clinic_id)
        if lease.clinic_id not in self.inbox._routes:
            raise PermissionError("Clínica não configurada")
        if (type(lease.item_digest) is not str or
                not _DIGEST.fullmatch(lease.item_digest)
                or type(lease.secret) is not str or len(lease.secret) < 32
                or type(lease.generation) is not int or lease.generation < 1):
            raise PermissionError("Reserva inválida")
        with self.inbox._write() as db:
            row = db.execute("""
                SELECT state,generation,lease_secret_hash,lease_expires
                FROM meta_mock_work_items WHERE clinic_id=? AND item_digest=?
            """, (lease.clinic_id,lease.item_digest)).fetchone()
            if row is None:
                raise PermissionError("Reserva inexistente")
            status, generation, saved_hash, expiry = row
            if (status != "claimed" or generation != lease.generation
                    or not compare_digest(saved_hash,
                        sha256(lease.secret.encode()).hexdigest())
                    or instant >= datetime.fromisoformat(expiry)):
                raise PermissionError("Reserva expirada, concluída ou substituída")
            updated = db.execute("""
                UPDATE meta_mock_work_items
                SET state='done', completed_at=?
                WHERE clinic_id=? AND item_digest=? AND state='claimed'
                      AND generation=?
            """, (instant.isoformat(),lease.clinic_id,lease.item_digest,
                  lease.generation))
            if updated.rowcount != 1:
                raise PermissionError("Conclusão conflitante")
        return {"synthetic_item_done": True, "patient_communication": False,
                "meta_ack_allowed": False, "bookings_created": 0,
                "provider_calls_made": 0, "simulation_only": True}

    def counts(self, *, clinic_id: str) -> dict:
        clinic = _check_clinic(clinic_id)
        if clinic not in self.inbox._routes:
            raise PermissionError("Clínica não configurada")
        with self.inbox._connection() as db:
            total = db.execute("""SELECT COUNT(*) FROM meta_mock_inbox
                                 WHERE clinic_id=?""", (clinic,)).fetchone()[0]
            rows = dict(db.execute("""
                SELECT state,COUNT(*) FROM meta_mock_work_items
                WHERE clinic_id=? GROUP BY state
            """, (clinic,)).fetchall())
        return {"clinic_id":clinic, "received_synthetic":total,
                "claimed":rows.get("claimed",0), "done":rows.get("done",0),
                "unclaimed":total-sum(rows.values()),
                "patient_data_processed":False, "provider_calls_made":0,
                "simulation_only":True}
