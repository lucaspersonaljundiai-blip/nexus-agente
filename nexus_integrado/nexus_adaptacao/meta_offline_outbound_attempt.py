"""OFFLINE outbound-worker lease/fencing and crash quarantine for Meta fixtures.

This is a LOCAL scheduling/worker *rehearsal*, not a real send queue.
It never calls Meta, does not authenticate a real worker, and must not be
connected to real patients or HTTP routes. An interrupted lease is UNKNOWN:
never automatically retry an external send based only on a timeout.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import re
import secrets

from .meta_offline_outbound_receipt import OfflineMetaReceiptReconciliation
from .rules import _ensure_aware

_INTENT = re.compile(r"[A-Za-z0-9_.:-]{4,128}\Z")
_WORKER = re.compile(r"[a-z][a-z0-9_-]{2,47}\Z")
_HEX = re.compile(r"[0-9a-f]{64}\Z")


@dataclass(frozen=True)
class OfflineMetaOutboundLease:
    clinic_id: str
    intent_digest: str = field(repr=False)
    worker_digest: str = field(repr=False)
    secret: str = field(repr=False)
    deadline: datetime
    generation: int = 1

    def __repr__(self) -> str:
        return ("OfflineMetaOutboundLease(clinic_id={!r}, "
                "generation=1, secret=<redacted>, "
                "intent_digest=<redacted>, worker_digest=<redacted>)"
                ).format(self.clinic_id)


class OfflineMetaOutboundAttemptGate:
    """Single attempt per synthetic intent; ambiguous outcomes are quarantined.

    A clinic-specific allowlist describes *local test harness* access only.
    Any production worker identity/authentication must be independent.
    """

    def __init__(self, receipts: OfflineMetaReceiptReconciliation, *,
                 lease_digest_key: bytes,
                 allowlisted_workers: dict[str, tuple[str, ...]]):
        if type(receipts) is not OfflineMetaReceiptReconciliation:
            raise TypeError("Offline receipt ledger required")
        bridge=receipts.bridge
        if (type(lease_digest_key) is not bytes or len(lease_digest_key)!=32
                or lease_digest_key in (
                    bridge._secret,bridge._signing_secret,
                    bridge.ledger._key,receipts._worker_key)):
            raise ValueError("Separate 32-byte synthetic lease key required")
        if (type(allowlisted_workers) is not dict
                or not allowlisted_workers
                or any(type(clinic) is not str or clinic not in bridge._routes
                       or type(workers) is not tuple or not workers
                       or len(set(workers))!=len(workers)
                       or any(type(w) is not str or not _WORKER.fullmatch(w)
                              for w in workers)
                       for clinic,workers in allowlisted_workers.items())):
            raise ValueError("Invalid local worker allowlist")
        self.receipts=receipts
        self._key=lease_digest_key
        self._allowed={c:frozenset(v) for c,v in allowlisted_workers.items()}
        with bridge.ledger._db() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS nexus_meta_mock_outbound_work (
                clinic_id TEXT NOT NULL,
                intent_digest TEXT NOT NULL,
                worker_digest TEXT NOT NULL,
                lease_digest TEXT NOT NULL,
                expires_at TEXT NOT NULL,
                state TEXT NOT NULL CHECK(
                    state IN ('leased','review_required','observed_acceptance')),
                review_reason TEXT,
                changed_at TEXT NOT NULL,
                PRIMARY KEY (clinic_id, intent_digest)
            )""")

    def _digest(self, clinic: str, domain: str, value: str) -> str:
        return hmac.new(self._key,
            ("nexus-meta-outbound-work-v1\0"+clinic+"\0"+domain+"\0"+
             value).encode(),hashlib.sha256).hexdigest()

    def _allowed_worker(self, clinic_id: str, worker_id: str) -> None:
        if (type(clinic_id) is not str or
                type(worker_id) is not str or
                clinic_id not in self._allowed or
                worker_id not in self._allowed[clinic_id]):
            raise PermissionError("Untrusted local worker or clinic")

    def _intent(self, clinic_id: str, intent_id: str) -> str:
        if type(intent_id) is not str or not _INTENT.fullmatch(intent_id):
            raise ValueError("Invalid synthetic intent")
        return self.receipts._digest("intent",clinic_id,intent_id)

    def claim_local_attempt(self, *, clinic_id: str, worker_id: str,
                            intent_id: str, now: datetime,
                            lease_seconds: int = 60) -> OfflineMetaOutboundLease | None:
        """One lease only; expired claims enter manual review, not a retry queue."""
        self._allowed_worker(clinic_id,worker_id)
        _ensure_aware(now)
        if type(lease_seconds) is not int or not 10<=lease_seconds<=300:
            raise ValueError("Invalid synthetic lease duration")
        digest=self._intent(clinic_id,intent_id)
        instant=now.astimezone(timezone.utc)
        with self.receipts.bridge.ledger._db() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                original=db.execute("""SELECT state FROM
                    nexus_meta_mock_outbound_intent
                    WHERE clinic_id=? AND intent_digest=?""",
                    (clinic_id,digest)).fetchone()
                if original is None:
                    raise PermissionError("Unregistered mock outbound intent")
                if original[0]!="prepared":
                    db.commit()
                    return None
                previous=db.execute("""SELECT state,expires_at FROM
                    nexus_meta_mock_outbound_work
                    WHERE clinic_id=? AND intent_digest=?""",
                    (clinic_id,digest)).fetchone()
                if previous:
                    if (previous[0]=="leased" and
                            instant>=datetime.fromisoformat(previous[1])):
                        db.execute("""UPDATE nexus_meta_mock_outbound_work
                            SET state='review_required',
                                review_reason='outcome_unknown_after_timeout',
                                lease_digest='',changed_at=?
                            WHERE clinic_id=? AND intent_digest=?
                                  AND state='leased'""",
                            (instant.isoformat(),clinic_id,digest))
                    db.commit()
                    return None
                bearer=secrets.token_urlsafe(32)
                worker=self._digest(clinic_id,"worker",worker_id)
                lease_digest=self._digest(clinic_id,"lease",bearer)
                deadline=instant+timedelta(seconds=lease_seconds)
                db.execute("""INSERT INTO nexus_meta_mock_outbound_work
                    (clinic_id,intent_digest,worker_digest,lease_digest,
                     expires_at,state,review_reason,changed_at)
                    VALUES (?,?,?,?,?,'leased',NULL,?)""",
                    (clinic_id,digest,worker,lease_digest,
                     deadline.isoformat(),instant.isoformat()))
                db.commit()
            except BaseException:
                db.rollback()
                raise
        return OfflineMetaOutboundLease(
            clinic_id,digest,worker,bearer,deadline)

    def finalize_local_attempt(self, *, lease: OfflineMetaOutboundLease,
                               now: datetime, outcome: str) -> dict:
        """Observe an already durable local acceptance, or quarantine.

        No receipt or HTTP action happens here. 'accepted_recorded' is only
        legitimate when the previously simulated reconciliation is persisted.
        Failures/timeouts/ambiguous responses require operator review.
        """
        if type(lease) is not OfflineMetaOutboundLease:
            raise TypeError("One-use synthetic worker lease required")
        _ensure_aware(now)
        if outcome not in ("accepted_recorded","outcome_unknown"):
            raise ValueError("Unsupported local outcome")
        clinic=lease.clinic_id
        if (type(clinic) is not str or clinic not in self._allowed or
                type(lease.intent_digest) is not str or
                not _HEX.fullmatch(lease.intent_digest) or
                type(lease.worker_digest) is not str or
                not _HEX.fullmatch(lease.worker_digest) or
                type(lease.secret) is not str or len(lease.secret)<32 or
                type(lease.generation) is not int or lease.generation!=1 or
                type(lease.deadline) is not datetime or
                lease.deadline.tzinfo is None or
                lease.deadline.utcoffset() is None):
            raise PermissionError("Invalid lease identity")
        instant=now.astimezone(timezone.utc)
        with self.receipts.bridge.ledger._db() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                row=db.execute("""SELECT state,worker_digest,lease_digest,
                    expires_at FROM nexus_meta_mock_outbound_work
                    WHERE clinic_id=? AND intent_digest=?""",
                    (clinic,lease.intent_digest)).fetchone()
                if row is None or row[0]!="leased":
                    raise PermissionError("Lease unavailable or already finalized")
                if (not hmac.compare_digest(row[1],lease.worker_digest)
                        or not hmac.compare_digest(row[2],
                            self._digest(clinic,"lease",lease.secret))
                        or datetime.fromisoformat(row[3])!=
                            lease.deadline.astimezone(timezone.utc)):
                    raise PermissionError("Forged or mismatched lease")
                if instant>=lease.deadline.astimezone(timezone.utc):
                    # Observing too late means we cannot trust what happened.
                    db.execute("""UPDATE nexus_meta_mock_outbound_work SET
                        state='review_required',review_reason='lease_expired',
                        lease_digest='',changed_at=?
                        WHERE clinic_id=? AND intent_digest=?""",
                        (instant.isoformat(),clinic,lease.intent_digest))
                    db.commit()
                    raise PermissionError("Expired lease quarantined for manual review")
                intent=db.execute("""SELECT state FROM
                    nexus_meta_mock_outbound_intent
                    WHERE clinic_id=? AND intent_digest=?""",
                    (clinic,lease.intent_digest)).fetchone()
                accepted=intent is not None and intent[0]=="accepted"
                complete=(outcome=="accepted_recorded" and accepted)
                reason=(None if complete else
                        "unverified_acceptance" if outcome=="accepted_recorded"
                        else "outcome_unknown")
                db.execute("""UPDATE nexus_meta_mock_outbound_work
                    SET state=?,review_reason=?,lease_digest='',changed_at=?
                    WHERE clinic_id=? AND intent_digest=?""",
                    ("observed_acceptance" if complete else "review_required",
                     reason,instant.isoformat(),clinic,lease.intent_digest))
                db.commit()
            except BaseException:
                db.rollback()
                raise
        return {"clinic_id":clinic,
                "mock_acceptance_observed":complete,
                "requires_manual_review":not complete,
                "auto_retry_authorized":False,"messages_sent":0,
                "provider_ack_allowed":False,"appointments_booked":0,
                "preproduction_only":True}

    def summary(self, *, clinic_id: str) -> dict:
        if type(clinic_id) is not str or clinic_id not in self._allowed:
            raise PermissionError("Clinic not allowed")
        with self.receipts.bridge.ledger._db() as db:
            grouped=dict(db.execute("""SELECT state,COUNT(*)
                FROM nexus_meta_mock_outbound_work
                WHERE clinic_id=? GROUP BY state""",(clinic_id,)).fetchall())
        return {"clinic_id":clinic_id,"active_leases":grouped.get("leased",0),
                "requires_manual_review":grouped.get("review_required",0),
                "mock_acceptance_observed":grouped.get("observed_acceptance",0),
                "auto_retry_authorized":False,"messages_sent":0,
                "preproduction_only":True}
