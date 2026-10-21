"""Strict OFFLINE reviewer of encrypted WhatsApp inbound events.

An authenticated production processor does NOT exist. This worker is for
fictional fixtures only. Claims are fenced by one-use random secrets, encrypted
events are decrypted *only* inside a SQLite transaction, and only nonidentifying
types/counters escape. Preview never sends, confirms, books, ACKs Meta, or
authorizes the real-world identity/consent of a sender.

Any ambiguous lease timeout or authentication failure is quarantined for
human review, not automatically retried. No plaintext logging or exports.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import hmac
import json
import re
import secrets

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .meta_encrypted_preproduction_inbox import WhatsAppEncryptedIngress
from .rules import _ensure_aware

_HEX = re.compile(r'[0-9a-f]{64}\Z')
_KIND = {'text','interactive','image','audio','video','document','location',
         'contacts','reaction','button','order','unknown','unsupported'}
_STATUS = {'sent','delivered','read','failed','deleted'}


@dataclass(frozen=True)
class EncryptedReviewLease:
    clinic_id: str
    event_ref: str = field(repr=False)
    lease_secret: str = field(repr=False)
    deadline: str
    generation: int

    def __repr__(self):
        return ("EncryptedReviewLease(clinic_id={!r}, generation={!r}, "
                "event_ref=<redacted>, lease_secret=<redacted>)").format(
                self.clinic_id,self.generation)


class EncryptedMetaPreviewWorker:
    """One-event-at-a-time local review, no external side effects."""

    def __init__(self, inbox: WhatsAppEncryptedIngress):
        if type(inbox) is not WhatsAppEncryptedIngress:
            raise TypeError('Encrypted preproduction inbox required')
        self.inbox = inbox
        with self.inbox._connection() as db:
            db.execute('''CREATE TABLE IF NOT EXISTS meta_encrypted_work (
                clinic_id TEXT NOT NULL,
                event_ref TEXT NOT NULL,
                state TEXT NOT NULL CHECK(state IN ('leased','review_required')),
                generation INTEGER NOT NULL CHECK(generation>0),
                lease_secret_hash TEXT NOT NULL,
                lease_expires TEXT NOT NULL,
                review_reason TEXT,
                reviewed_at TEXT,
                PRIMARY KEY(clinic_id,event_ref),
                FOREIGN KEY(clinic_id,event_ref)
                    REFERENCES meta_encrypted_ingress(clinic_id,event_ref))''')

    def _authorized_clinic(self, clinic: str):
        if type(clinic) is not str or clinic not in self.inbox._keys:
            raise PermissionError('Unconfigured clinic')

    def claim_next(self, *, clinic_id: str, now: datetime,
                   lease_seconds: int = 60) -> EncryptedReviewLease | None:
        self._authorized_clinic(clinic_id)
        _ensure_aware(now)
        if type(lease_seconds) is not int or not 10<=lease_seconds<=300:
            raise ValueError('Invalid claim duration')
        instant=now.astimezone(timezone.utc)
        with self.inbox._write() as db:
            rows=db.execute('''SELECT i.event_ref,i.expires_at,
                w.state,w.generation,w.lease_expires
                FROM meta_encrypted_ingress i
                LEFT JOIN meta_encrypted_work w
                  ON w.clinic_id=i.clinic_id AND w.event_ref=i.event_ref
                WHERE i.clinic_id=?
                ORDER BY i.received_at,i.event_ref''',(clinic_id,)).fetchall()
            for ref,expires,state,generation,lease_expires in rows:
                if type(ref) is not str or not _HEX.fullmatch(ref):
                    raise ValueError('Invalid encrypted event identity')
                if state=='review_required':
                    continue
                if state=='leased':
                    if (type(lease_expires) is not str or
                        datetime.fromisoformat(lease_expires)<=instant):
                        # A worker may have crashed after observing sensitive
                        # content. Never replay an uncertain interaction.
                        db.execute('''UPDATE meta_encrypted_work
                            SET state='review_required',
                            review_reason='lease_expired',
                            reviewed_at=?,lease_secret_hash=''
                            WHERE clinic_id=? AND event_ref=? AND state='leased' ''',
                            (instant.isoformat(),clinic_id,ref))
                    continue
                if datetime.fromisoformat(expires)<=instant:
                    # Already beyond the declared retention; no new preview.
                    # Do not delete unknown/unprocessed evidence automatically.
                    continue
                token=secrets.token_urlsafe(32)
                digest=sha256(token.encode('ascii')).hexdigest()
                end=(instant+timedelta(seconds=lease_seconds)).isoformat()
                db.execute('''INSERT INTO meta_encrypted_work
                    (clinic_id,event_ref,state,generation,lease_secret_hash,
                     lease_expires,review_reason,reviewed_at)
                    VALUES (?,?,'leased',1,?,?,NULL,NULL)''',
                    (clinic_id,ref,digest,end))
                return EncryptedReviewLease(
                    clinic_id,ref,token,end,1)
        return None

    def preview_and_quarantine(self, *, lease: EncryptedReviewLease,
                               now: datetime) -> dict:
        """Decrypt in memory and record review, not successful processing."""
        if type(lease) is not EncryptedReviewLease:
            raise TypeError('One-use review lease required')
        self._authorized_clinic(lease.clinic_id)
        _ensure_aware(now)
        if (type(lease.event_ref) is not str or not _HEX.fullmatch(lease.event_ref)
                or type(lease.lease_secret) is not str
                or len(lease.lease_secret)<32
                or type(lease.generation) is not int or lease.generation!=1):
            raise PermissionError('Invalid reviewer lease')
        instant=now.astimezone(timezone.utc)
        with self.inbox._write() as db:
            row=db.execute('''SELECT w.state,w.generation,w.lease_secret_hash,
                w.lease_expires,i.kind,i.nonce,i.ciphertext
                FROM meta_encrypted_work w
                JOIN meta_encrypted_ingress i
                ON i.clinic_id=w.clinic_id AND i.event_ref=w.event_ref
                WHERE w.clinic_id=? AND w.event_ref=?''',
                (lease.clinic_id,lease.event_ref)).fetchone()
            if row is None:
                raise PermissionError('Unknown reviewer lease')
            state,generation,recorded,expires,kind,nonce,ciphertext=row
            if (state!='leased' or generation!=lease.generation or
                    not hmac.compare_digest(
                        recorded,sha256(lease.lease_secret.encode()).hexdigest())
                    or instant>=datetime.fromisoformat(expires)):
                raise PermissionError('Expired or superseded reviewer lease')
            try:
                clear=AESGCM(self.inbox._keys[lease.clinic_id]).decrypt(
                    nonce,ciphertext,self.inbox._aad(
                        lease.clinic_id,lease.event_ref,kind))
                doc=self.inbox._strict_doc(clear)
                entry=doc['entry']
                if type(entry) is not list or len(entry)!=1:
                    raise ValueError('Unexpected event')
                changes=entry[0]['changes']
                if type(changes) is not list or len(changes)!=1:
                    raise ValueError('Unexpected event')
                value=changes[0]['value']
                if (value.get('metadata',{}).get('phone_number_id')!=
                        self.inbox._routes[lease.clinic_id]):
                    raise ValueError('Tenant binding mismatch')
                items=value.get('messages' if kind=='message' else 'statuses')
                if type(items) is not list or len(items)!=1:
                    raise ValueError('Unexpected event shape')
                if kind=='message':
                    subkind=items[0].get('type')
                    if type(subkind) is not str or subkind not in _KIND:
                        subkind='unsupported'
                elif kind=='status':
                    subkind=items[0].get('status')
                    if subkind not in _STATUS:
                        raise ValueError('Unknown status')
                else:
                    raise ValueError('Unknown kind')
                reason='encrypted_preview_complete'
                clean=True
            except (InvalidTag,ValueError,TypeError,KeyError,AttributeError,
                    UnicodeDecodeError,json.JSONDecodeError,IndexError):
                # Even tampered ciphertext must be persistently quarantined.
                # Never log either the payload, a number or a patient name.
                reason='encrypted_evidence_invalid'
                subkind='unreadable'
                clean=False
            db.execute('''UPDATE meta_encrypted_work
                SET state='review_required',review_reason=?,reviewed_at=?,
                    lease_secret_hash=''
                WHERE clinic_id=? AND event_ref=? AND state='leased' ''',
                (reason,instant.isoformat(),lease.clinic_id,lease.event_ref))
            return {
                'clinic_id':lease.clinic_id,
                'event_kind':kind,
                'category':subkind,
                'ciphertext_integrity_verified':clean,
                'manual_review_required':True,
                'processed_business_event':False,
                'patient_identity_verified':False,
                'appointment_confirmed':False,
                'meta_post_ack_allowed':False,
                'outbound_messages_sent':0,
                'preproduction_only':True,
            }

    def summary(self, *, clinic_id: str) -> dict:
        self._authorized_clinic(clinic_id)
        with self.inbox._connection() as db:
            total=db.execute('''SELECT COUNT(*) FROM meta_encrypted_ingress
                WHERE clinic_id=?''',(clinic_id,)).fetchone()[0]
            rows=dict(db.execute('''SELECT state,COUNT(*) FROM meta_encrypted_work
                WHERE clinic_id=? GROUP BY state''',(clinic_id,)).fetchall())
        return {
            'clinic_id':clinic_id,'encrypted_events':total,
            'leased':rows.get('leased',0),
            'requires_manual_review':rows.get('review_required',0),
            'not_claimed':total-sum(rows.values()),
            'provider_ack_allowed':False,
            'business_actions_performed':0,
            'preproduction_only':True,
        }
