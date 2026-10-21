"""Preproduction encrypted durable WhatsApp webhook inbox (NO public endpoint).

Accepts correctly HMAC-signed Cloud API payloads, extracts message/status event
identities, and commits AES-256-GCM encrypted per-event envelopes atomically.
Unlike the mock-only inbox, the parser understands Meta-like message/status
events; use only fictional fixtures until an audited HTTPS ingress, KMS and
authorized consumer are available.

NEVER attach a production webhook to this class as-is. No provider ACK is
authorized by its return value. It sends nothing and cannot confirm bookings.
"""
from __future__ import annotations

from contextlib import contextmanager, closing
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import hmac
import json
import os
from pathlib import Path
import re
import sqlite3

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .integration_envelope import (
    inspect_signed_webhook, _reject_duplicate_json_fields,
)
from .rules import _ensure_aware

_CLINIC = re.compile(r'[a-z0-9][a-z0-9_-]{1,63}\Z')
_PHONE = re.compile(r'[0-9]{5,40}\Z')
_EVENT_ID = re.compile(r'[A-Za-z0-9_.:/+=-]{4,512}\Z')
_STATUS = frozenset(('sent', 'delivered', 'read', 'failed', 'deleted'))
_SCHEMA = b'nexus-meta-preproduction-envelope-v1'
_MAX_BYTES = 64 * 1024
_MAX_EVENTS = 50


class WhatsAppEncryptedIngress:
    """Scoped encrypted inbound spool; only a test harness may call it."""

    def __init__(self, path: str | Path, *, app_secret: bytes,
                 index_key: bytes, data_keys: dict[str, bytes],
                 clinic_phone_ids: dict[str, str], retention_days: int = 7):
        if type(app_secret) is not bytes or len(app_secret) < 32:
            raise ValueError('App secret required')
        if type(index_key) is not bytes or len(index_key) != 32:
            raise ValueError('Index key must be 32 bytes')
        if (type(data_keys) is not dict or type(clinic_phone_ids) is not dict
                or not data_keys or set(data_keys) != set(clinic_phone_ids)
                or any(type(clinic) is not str or not _CLINIC.fullmatch(clinic)
                       or type(key) is not bytes or len(key) != 32
                       for clinic, key in data_keys.items())
                or any(type(phone) is not str or not _PHONE.fullmatch(phone)
                       for phone in clinic_phone_ids.values())
                or len(set(clinic_phone_ids.values())) != len(clinic_phone_ids)
                or len(set(data_keys.values())) != len(data_keys)):
            raise ValueError('Ambiguous clinic routing or encryption keys')
        if type(retention_days) is not int or not 1 <= retention_days <= 30:
            raise ValueError('Unsupported retention policy')
        self._secret = app_secret
        self._index_key = index_key
        self._keys = dict(data_keys)
        self._routes = dict(clinic_phone_ids)
        self._retention = timedelta(days=retention_days)
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.path.touch(mode=0o600, exist_ok=True)
        if os.name == 'posix':
            os.chmod(self.path, 0o600)
        with self._connection() as db:
            db.execute('''CREATE TABLE IF NOT EXISTS meta_encrypted_ingress (
                clinic_id TEXT NOT NULL,
                event_ref TEXT NOT NULL,
                event_hash TEXT NOT NULL,
                kind TEXT NOT NULL CHECK(kind IN ('message','status')),
                nonce BLOB NOT NULL,
                ciphertext BLOB NOT NULL,
                received_at TEXT NOT NULL,
                expires_at TEXT NOT NULL,
                PRIMARY KEY(clinic_id,event_ref))''')
            db.execute('''CREATE INDEX IF NOT EXISTS ix_ingress_retention
                          ON meta_encrypted_ingress(expires_at)''')

    @contextmanager
    def _connection(self):
        with closing(sqlite3.connect(
                str(self.path), timeout=15, isolation_level=None)) as db:
            db.execute('PRAGMA busy_timeout=15000')
            db.execute('PRAGMA secure_delete=ON')
            yield db

    @contextmanager
    def _write(self):
        with self._connection() as db:
            db.execute('BEGIN IMMEDIATE')
            try:
                yield db
                db.execute('COMMIT')
            except BaseException:
                db.execute('ROLLBACK')
                raise

    def _digest(self, clinic: str, domain: bytes, payload: bytes) -> str:
        return hmac.new(
            self._index_key,
            b'nexus-meta-ingress-v1\0'+clinic.encode('utf-8')+
            b'\0'+domain+b'\0'+payload,sha256).hexdigest()

    @staticmethod
    def _aad(clinic: str, digest: str, kind: str):
        return b'\0'.join((_SCHEMA,clinic.encode('utf-8'),
                           digest.encode('ascii'),kind.encode('ascii')))

    @staticmethod
    def _strict_doc(raw: bytes):
        def reject_constant(_):
            raise ValueError('Nonfinite JSON')
        doc=json.loads(raw,object_pairs_hook=_reject_duplicate_json_fields,
                       parse_constant=reject_constant)
        if type(doc) is not dict or set(doc) != {'object','entry'}:
            raise ValueError('Unexpected webhook envelope')
        if doc['object'] != 'whatsapp_business_account':
            raise ValueError('Unexpected webhook object')
        return doc

    def _items(self, raw: bytes, clinic: str):
        doc=self._strict_doc(raw)
        phone=self._routes[clinic]
        extracted=[]
        for entry in doc['entry']:
            for change in entry['changes']:
                data=change['value']
                if (type(data.get('metadata')) is not dict or
                    data['metadata'].get('phone_number_id') != phone):
                    raise ValueError('Message routed to wrong clinic')
                messages=data.get('messages',[])
                statuses=data.get('statuses',[])
                if (type(messages) is not list or type(statuses) is not list
                        or bool(messages)==bool(statuses)):
                    raise ValueError('Ambiguous or empty message/status event')
                kind='message' if messages else 'status'
                for item in messages if messages else statuses:
                    if type(item) is not dict:
                        raise ValueError('Invalid event')
                    event_id=item.get('id')
                    if type(event_id) is not str or not _EVENT_ID.fullmatch(event_id):
                        raise ValueError('Invalid provider event identity')
                    if kind=='status':
                        stat=item.get('status')
                        ts=item.get('timestamp')
                        if (type(stat) is not str or stat not in _STATUS
                                or type(ts) is not str
                                or not re.fullmatch(r'[0-9]{10,11}',ts)):
                            raise ValueError('Invalid status identity')
                        discriminator='\0'.join((event_id,stat,ts))
                    else:
                        discriminator=event_id
                    # Persist only the verified relevant change and ONE event,
                    # never a plaintext record. Preserve provider metadata.
                    change_copy={
                        'field':'messages',
                        'value':{'messaging_product':'whatsapp',
                                 'metadata':data['metadata'],
                                 ('messages' if kind=='message' else 'statuses'):[item]},
                    }
                    canonical=json.dumps(
                        {'object':'whatsapp_business_account',
                         'entry':[{'changes':[change_copy]}]},
                        ensure_ascii=False,sort_keys=True,
                        separators=(',',':'),allow_nan=False).encode()
                    event_ref=self._digest(
                        clinic,('id:'+kind).encode(),discriminator.encode())
                    event_hash=self._digest(clinic,b'payload',canonical)
                    extracted.append((event_ref,event_hash,kind,canonical))
                    if len(extracted)>_MAX_EVENTS:
                        raise ValueError('Inbound webhook batch too large')
        if not extracted:
            raise ValueError('No deliverable events')
        if len({e[0] for e in extracted})!=len(extracted):
            raise ValueError('Repeated identities within webhook batch')
        return extracted

    def persist_signed(self, raw: bytes, signature: str, *, now: datetime) -> dict:
        """Durably encrypt a full HMAC-checked *fictional* webhook batch.

        No response here means permission to ACK a real Meta POST. For a live
        deployment, replace this manually invoked boundary with a reviewed
        HTTPS adapter, KMS, encrypted worker and provider retry contract.
        """
        _ensure_aware(now)
        if type(raw) is not bytes or not 0 < len(raw) <= _MAX_BYTES:
            raise ValueError('Webhook size exceeds encrypted inbox policy')
        proof=inspect_signed_webhook(
            raw,signature,app_secret=self._secret,clinic_phone_ids=self._routes)
        clinic=proof['clinic_id']
        items=self._items(raw,clinic)
        now_iso=now.astimezone(timezone.utc).isoformat()
        expires=(now+self._retention).astimezone(timezone.utc).isoformat()
        inserted=0
        with self._write() as db:
            for event_ref,event_hash,kind,canonical in items:
                old=db.execute('''SELECT event_hash FROM meta_encrypted_ingress
                    WHERE clinic_id=? AND event_ref=?''',(clinic,event_ref)).fetchone()
                if old is not None:
                    if not hmac.compare_digest(old[0],event_hash):
                        raise ValueError('Conflicting provider event replay')
                    continue
                nonce=os.urandom(12)
                ciphertext=AESGCM(self._keys[clinic]).encrypt(
                    nonce,canonical,self._aad(clinic,event_ref,kind))
                db.execute('''INSERT INTO meta_encrypted_ingress
                    (clinic_id,event_ref,event_hash,kind,nonce,ciphertext,
                     received_at,expires_at) VALUES (?,?,?,?,?,?,?,?)''',
                    (clinic,event_ref,event_hash,kind,nonce,ciphertext,
                     now_iso,expires))
                inserted+=1
        return {
            'clinic_id':clinic,'new_events':inserted,
            'duplicates':len(items)-inserted,
            'events_durably_encrypted':True,
            'provider_ack_allowed':False,
            'live_whatsapp_connected':False,
            'worker_processing_enabled':False,
            'messages_sent':0,'bookings_confirmed':0,
            'preproduction_only':True,
        }

    def counts(self, clinic: str) -> dict:
        if clinic not in self._keys:
            raise PermissionError('Unknown clinic')
        with self._connection() as db:
            return dict(db.execute('''SELECT kind,COUNT(*) FROM
                meta_encrypted_ingress WHERE clinic_id=? GROUP BY kind''',
                (clinic,)).fetchall())

    def expire(self, *, now: datetime) -> int:
        """Fail closed: unprocessed ciphertext MUST NOT be silently erased.

        This prototype has no independently authorized resolution or deletion
        protocol. Expired records require a privacy/operational review rather
        than automatic deletion, including after a crash. A production system
        must implement an audited retention and erasure workflow that considers
        consumer state, pending obligations, backups, and LGPD requirements.
        """
        _ensure_aware(now)
        with self._write() as db:
            due=db.execute('''SELECT COUNT(*) FROM meta_encrypted_ingress
                WHERE expires_at<=?''',
                (now.astimezone(timezone.utc).isoformat(),)).fetchone()[0]
            if due:
                raise RuntimeError('Expired encrypted messages require supervised retention review')
            return 0
