"""Clinic-scoped one-use grants for the OFFLINE WhatsApp encrypted preview.

Not an authentication service or production authorization. The operator-facing
issuance method is only for a trusted local test harness: it is NOT connected to
a real identity provider, Meta, a KMS, a public HTTP route or live patients.

All worker permits are ephemeral, bound to clinic/action/event, use random
bearer tokens, and store only keyed token digests in a transactional SQLite
registry. A grant cannot authorize sending, booking, replying or Meta ACKs.
"""
from __future__ import annotations

from contextlib import closing, contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import hmac
import re
import secrets
import sqlite3

from .meta_encrypted_preproduction_inbox import WhatsAppEncryptedIngress
from .meta_encrypted_preview_worker import (
    EncryptedMetaPreviewWorker, EncryptedReviewLease,
)
from .rules import _ensure_aware

_WORKER_ID = re.compile(r'[a-z][a-z0-9_-]{2,47}\Z')
_DIGEST = re.compile(r'[0-9a-f]{64}\Z')
_ACTIONS = frozenset({'claim_preview', 'inspect_preview'})


@dataclass(frozen=True)
class OfflineWorkerPermit:
    """Opaque one-use scoped local bearer grant. Token never in repr."""

    clinic_id: str
    action: str
    event_ref: str | None
    expires_at: datetime
    secret: str = field(repr=False)

    def __repr__(self):
        return ('OfflineWorkerPermit(action={!r}, clinic_id={!r}, '
                'secret=<redacted>, event_ref=<redacted>)').format(
                    self.action, self.clinic_id)


class OfflineMetaWorkerPermitAuthority:
    """Persistently fence grants before any fake worker operation occurs."""

    def __init__(self, inbox: WhatsAppEncryptedIngress, *,
                 permit_key: bytes, allowlisted_workers: dict[str, tuple[str, ...]]):
        if type(inbox) is not WhatsAppEncryptedIngress:
            raise TypeError('Encrypted offline inbox required')
        if type(permit_key) is not bytes or len(permit_key)!=32:
            raise ValueError('32-byte independent permit key required')
        if (type(allowlisted_workers) is not dict or
            not allowlisted_workers or
            any(type(clinic) is not str or clinic not in inbox._keys or
                type(worker_ids) is not tuple or not worker_ids or
                len(set(worker_ids))!=len(worker_ids) or
                any(type(w) is not str or not _WORKER_ID.fullmatch(w)
                    for w in worker_ids)
                for clinic,worker_ids in allowlisted_workers.items())):
            raise ValueError('Invalid offline worker permissions')
        if permit_key in inbox._keys.values() or permit_key==inbox._index_key:
            raise ValueError('Permit key must be separate from encryption/index keys')
        self._inbox = inbox
        self._key = permit_key
        self._allowed = {c:frozenset(ids) for c,ids in allowlisted_workers.items()}
        with self._inbox._connection() as db:
            db.execute('''CREATE TABLE IF NOT EXISTS meta_offline_worker_permits (
                clinic_id TEXT NOT NULL,
                token_digest TEXT NOT NULL,
                action TEXT NOT NULL,
                event_ref TEXT,
                worker_digest TEXT NOT NULL,
                expires_at TEXT NOT NULL,
                consumed_at TEXT,
                PRIMARY KEY(clinic_id,token_digest))''')

    def _digest(self, clinic: str, domain: str, value: str) -> str:
        return hmac.new(
            self._key, ('nexus-offline-worker-v1\0'+clinic+'\0'+domain+
                        '\0'+value).encode('utf-8'), sha256).hexdigest()

    def issue_test_permit(self, *, clinic_id: str, worker_id: str,
                          action: str, now: datetime,
                          event_ref: str | None = None,
                          ttl_seconds: int = 90) -> OfflineWorkerPermit:
        """TRUSTED TEST PROVISIONING ONLY, never expose over a client API."""
        _ensure_aware(now)
        if (type(clinic_id) is not str or clinic_id not in self._allowed or
                type(worker_id) is not str or worker_id not in self._allowed[clinic_id]):
            raise PermissionError('Worker not provisioned for clinic')
        if type(action) is not str or action not in _ACTIONS:
            raise ValueError('Unsupported worker action')
        if (type(ttl_seconds) is not int or
                not 10 <= ttl_seconds <= 300):
            raise ValueError('Worker permit TTL must be bounded')
        if (action=='inspect_preview' and
            (type(event_ref) is not str or not _DIGEST.fullmatch(event_ref))):
            raise ValueError('Inspect permit must bind exact encrypted event')
        if action=='claim_preview' and event_ref is not None:
            raise ValueError('Claim permit must not include an event')
        expires=now.astimezone(timezone.utc)+timedelta(seconds=ttl_seconds)
        secret=secrets.token_urlsafe(32)
        token_digest=self._digest(clinic_id,'permit',secret)
        worker_digest=self._digest(clinic_id,'worker',worker_id)
        with self._inbox._write() as db:
            db.execute('''INSERT INTO meta_offline_worker_permits
                (clinic_id,token_digest,action,event_ref,worker_digest,
                 expires_at,consumed_at)
                VALUES (?,?,?,?,?,?,NULL)''',
                (clinic_id,token_digest,action,event_ref,worker_digest,
                 expires.isoformat()))
        return OfflineWorkerPermit(clinic_id,action,event_ref,expires,secret)

    def consume(self, permit: OfflineWorkerPermit, *, clinic_id: str,
                action: str, now: datetime,
                event_ref: str | None = None) -> None:
        """Atomically consume the grant. Replay is always denied."""
        if type(permit) is not OfflineWorkerPermit:
            raise PermissionError('Worker permit required')
        _ensure_aware(now)
        if (type(clinic_id) is not str or clinic_id not in self._allowed or
                permit.clinic_id != clinic_id or permit.action != action or
                permit.event_ref != event_ref or
                type(permit.secret) is not str or len(permit.secret)<40):
            raise PermissionError('Permit scope mismatch')
        instant=now.astimezone(timezone.utc)
        token_digest=self._digest(clinic_id,'permit',permit.secret)
        with self._inbox._write() as db:
            row=db.execute('''SELECT action,event_ref,expires_at,consumed_at
                FROM meta_offline_worker_permits
                WHERE clinic_id=? AND token_digest=?''',
                (clinic_id,token_digest)).fetchone()
            if (row is None or row[0]!=action or row[1]!=event_ref or
                    row[3] is not None or
                    instant>=datetime.fromisoformat(row[2])):
                raise PermissionError('Expired, spent or invalid worker permit')
            updated=db.execute('''UPDATE meta_offline_worker_permits
                SET consumed_at=? WHERE clinic_id=? AND token_digest=?
                AND consumed_at IS NULL''',
                (instant.isoformat(),clinic_id,token_digest))
            if updated.rowcount!=1:
                raise PermissionError('Worker permit already consumed')

    def counts(self, *, clinic_id: str) -> dict:
        if type(clinic_id) is not str or clinic_id not in self._allowed:
            raise PermissionError('Unconfigured clinic')
        with self._inbox._connection() as db:
            total,spent=db.execute('''SELECT COUNT(*),
                COUNT(consumed_at) FROM meta_offline_worker_permits
                WHERE clinic_id=?''',(clinic_id,)).fetchone()
        return {'clinic_id':clinic_id,'issued_local':total,
                'consumed_local':spent,
                'live_provider_permissions_granted':False,
                'whatsapp_messages_sent':0,
                'preproduction_only':True}


class AuthorizedOfflineMetaPreview:
    """Authorization facade; requires a fresh grant for EVERY worker action.

    The underlying worker is deliberately accessible only inside the Python
    test service boundary. Do not publish it as a production API.
    """

    def __init__(self, worker: EncryptedMetaPreviewWorker,
                 authority: OfflineMetaWorkerPermitAuthority):
        if type(worker) is not EncryptedMetaPreviewWorker or (
                type(authority) is not OfflineMetaWorkerPermitAuthority or
                worker.inbox.path!=authority._inbox.path):
            raise TypeError('Worker and permit authority must share offline inbox')
        self._worker=worker
        self._authority=authority

    def claim(self, *, permit: OfflineWorkerPermit, now: datetime,
              lease_seconds: int = 60) -> EncryptedReviewLease | None:
        # Consume before touching the inbox; a failed claim burns its grant
        # rather than allowing later use against a changed tenant state.
        if type(permit) is not OfflineWorkerPermit:
            raise PermissionError('Permit required')
        self._authority.consume(
            permit,clinic_id=permit.clinic_id,
            action='claim_preview',now=now)
        return self._worker.claim_next(
            clinic_id=permit.clinic_id,now=now,lease_seconds=lease_seconds)

    def inspect(self, *, permit: OfflineWorkerPermit,
                lease: EncryptedReviewLease, now: datetime) -> dict:
        if type(permit) is not OfflineWorkerPermit or type(lease) is not EncryptedReviewLease:
            raise PermissionError('Scoped permit and reviewer lease required')
        self._authority.consume(
            permit,clinic_id=lease.clinic_id,
            action='inspect_preview',event_ref=lease.event_ref,now=now)
        return self._worker.preview_and_quarantine(lease=lease,now=now)
