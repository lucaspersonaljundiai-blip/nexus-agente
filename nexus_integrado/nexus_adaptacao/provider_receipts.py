"""SQLite audit of authenticated WhatsApp *status-only* webhooks, offline harness.

Not a delivery service, billing authority or guaranteed exactly-once mechanism.
Only a status-only, HMAC-authenticated event reaches persistence; no names,
phone numbers, clinical text, external message IDs, or access tokens are stored.
"""
from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
import hashlib
import hmac
import json
import re
import sqlite3

from .integration_envelope import inspect_signed_webhook

_ID = re.compile(r'^[A-Za-z0-9_.:-]{4,256}$')
_LEVELS = {'sent': 1, 'delivered': 2, 'read': 3}


class ProviderReceiptLedger:
    def __init__(self, db_path: str | Path, *, digest_key: bytes):
        if not isinstance(digest_key, bytes) or len(digest_key) < 32:
            raise ValueError('Chave de pseudonimização inadequada')
        self.key = digest_key
        self.path = Path(db_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._db() as db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS nexus_provider_status (
                    clinic TEXT NOT NULL, message_digest TEXT NOT NULL,
                    state TEXT NOT NULL, status_time TEXT NOT NULL,
                    PRIMARY KEY (clinic, message_digest)
                );
                CREATE TABLE IF NOT EXISTS nexus_provider_receipts (
                    clinic TEXT NOT NULL, receipt_digest TEXT NOT NULL,
                    PRIMARY KEY (clinic, receipt_digest)
                );
                CREATE TABLE IF NOT EXISTS nexus_receipt_incidents (
                    clinic TEXT NOT NULL, receipt_digest TEXT NOT NULL, code TEXT NOT NULL,
                    PRIMARY KEY (clinic, receipt_digest)
                );
            ''')

    @contextmanager
    def _db(self):
        db = sqlite3.connect(str(self.path), timeout=15, isolation_level=None)
        try:
            db.execute('PRAGMA busy_timeout=15000')
            yield db
        finally:
            db.close()

    def _digest(self, *parts: str) -> str:
        return hmac.new(self.key, '\0'.join(parts).encode('utf-8'), hashlib.sha256).hexdigest()

    def ingest(self, *, raw: bytes, signature: str, app_secret: bytes,
               clinic_phone_ids: dict[str, str]) -> dict:
        """Verify raw bytes, reject inbound/mixed payloads, atomically reconcile.

        A single signed webhook is not evidence a patient was served: neither
        outbound delivery nor clinic/patient/message-kind linking is established.
        """
        route = inspect_signed_webhook(raw, signature, app_secret=app_secret,
                                       clinic_phone_ids=clinic_phone_ids)
        doc = json.loads(raw)
        entries = doc['entry']
        if len(entries) != 1 or len(entries[0]['changes']) != 1:
            raise ValueError('Status-only envelope must have one change')
        content = entries[0]['changes'][0]['value']
        if 'messages' in content or 'contacts' in content or 'errors' in content:
            raise ValueError('Mixed inbound/status events not supported')
        statuses = content.get('statuses')
        if type(statuses) is not list or not 1 <= len(statuses) <= 100:
            raise ValueError('Status list invalid')
        valid: list[tuple[str, str, str]] = []
        for row in statuses:
            if type(row) is not dict or set(row) - {'id', 'status', 'timestamp'}:
                raise ValueError('Extra sensitive data in status event')
            mid, state, ts = row.get('id'), row.get('status'), row.get('timestamp')
            if not isinstance(mid, str) or not _ID.fullmatch(mid):
                raise ValueError('Message ID invalid')
            if state not in (*_LEVELS, 'failed'):
                raise ValueError('State invalid')
            if not isinstance(ts, str) or not re.fullmatch(r'[0-9]{10,13}', ts):
                raise ValueError('Timestamp invalid')
            valid.append((mid, state, ts))
        clinic = route['clinic_id']
        inserted = 0
        conflicts = 0
        with self._db() as db:
            db.execute('BEGIN IMMEDIATE')
            try:
                for msg_id, state, ts in valid:
                    identity = self._digest(clinic, msg_id)
                    receipt = self._digest(clinic, msg_id, state, ts)
                    if not db.execute('INSERT OR IGNORE INTO nexus_provider_receipts VALUES (?,?)',
                                      (clinic, receipt)).rowcount:
                        continue
                    inserted += 1
                    old = db.execute('SELECT state, status_time FROM nexus_provider_status WHERE clinic=? AND message_digest=?',
                                     (clinic, identity)).fetchone()
                    if old is None:
                        db.execute('INSERT INTO nexus_provider_status VALUES (?,?,?,?)', (clinic, identity, state, ts))
                    elif state == 'failed' or old[0] == 'failed':
                        # An earlier delivered/read may not be overturned by a
                        # later failure; contradicted receipts need manual review.
                        if state != old[0]:
                            conflicts += 1
                            db.execute('INSERT OR IGNORE INTO nexus_receipt_incidents VALUES (?,?,?)',
                                       (clinic, receipt, 'contradictory_status'))
                        if old[0] == 'failed' and state in _LEVELS:
                            db.execute('UPDATE nexus_provider_status SET state=?,status_time=? WHERE clinic=? AND message_digest=?',
                                       (state, ts, clinic, identity))
                    elif _LEVELS[state] > _LEVELS[old[0]]:
                        db.execute('UPDATE nexus_provider_status SET state=?,status_time=? WHERE clinic=? AND message_digest=?',
                                   (state, ts, clinic, identity))
                db.commit()
            except Exception:
                db.rollback()
                raise
        return {'clinic_id': clinic, 'accepted_receipts': inserted,
                'duplicate_receipts': len(valid) - inserted, 'conflicts_for_review': conflicts,
                'provider_calls': 0, 'patient_messages_parsed': False,
                'patient_billable_count': 0, 'offline_only': True,
                'manual_review_required': self.unresolved_conflicts(clinic_id=clinic) > 0}

    def unresolved_conflicts(self, *, clinic_id: str) -> int:
        if not isinstance(clinic_id, str) or not clinic_id:
            raise ValueError('Clínica inválida')
        with self._db() as db:
            return db.execute('SELECT COUNT(*) FROM nexus_receipt_incidents WHERE clinic=?',
                              (clinic_id,)).fetchone()[0]

    def state(self, *, clinic_id: str, external_message_id: str) -> str | None:
        if not isinstance(clinic_id, str) or not clinic_id or not isinstance(external_message_id, str):
            raise ValueError('Lookup invalid')
        with self._db() as db:
            row = db.execute('SELECT state FROM nexus_provider_status WHERE clinic=? AND message_digest=?',
                             (clinic_id, self._digest(clinic_id, external_message_id))).fetchone()
        return row[0] if row else None
