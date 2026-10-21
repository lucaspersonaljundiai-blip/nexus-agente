"""Derived customer-service window for OFFLINE WhatsApp Cloud drafts.

A fresh inbound message must first pass Meta HMAC verification and enter the
encrypted inbox. A separate trusted local opt-in *attestation* is mandatory.
Neither an inbound message nor a signed receipt proves human/patient identity,
legal consent or production eligibility. Nothing in this module sends WhatsApp.

Only synthetic fixtures: operator-attestation issuance is not authenticated by
a production identity provider, and no public endpoint may expose this object.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from hashlib import sha256
import hmac
import json
import re

from .meta_cloud_interactive_draft import MetaCloudInteractiveBuilder
from .meta_encrypted_preproduction_inbox import WhatsAppEncryptedIngress
from .rules import _ensure_aware

_PHONE = re.compile(r'[0-9]{8,15}\Z')
_DIGEST = re.compile(r'[0-9a-f]{64}\Z')
_WINDOW=timedelta(hours=24)
_SKEW=timedelta(seconds=30)

# Only parse a narrow, synthetic subset of Meta inbound for window eligibility.
# Other encrypted events remain available for manual review, not automatic reply.
_WAMID = re.compile(r'wamid\\.[A-Za-z0-9_.:-]{4,512}\\Z')
_CHOICE = re.compile(r'[A-Za-z0-9_.:-]{1,160}\\Z')


def _validate_window_message(event: dict) -> None:
    """A signature proves transport integrity, not that a payload is usable."""
    if type(event) is not dict:
        raise ValueError('Inbound item must be an object')
    event_type=event.get('type')
    if event_type=='text':
        content=event.get('text')
        if (type(content) is not dict or
                type(content.get('body')) is not str or
                not 1<=len(content['body'])<=4096 or
                not content['body'].strip()):
            raise ValueError('Invalid inbound text for reply window')
        return
    if event_type=='interactive':
        context=event.get('context')
        interactive=event.get('interactive')
        if (type(context) is not dict or
                type(context.get('id')) is not str or
                not _WAMID.fullmatch(context['id']) or
                type(interactive) is not dict):
            raise ValueError('Unbound interactive reply')
        kind=interactive.get('type')
        if kind not in ('button_reply','list_reply'):
            raise ValueError('Unsupported interactive choice')
        reply=interactive.get(kind)
        if (type(reply) is not dict or
                type(reply.get('id')) is not str or
                not _CHOICE.fullmatch(reply['id'])):
            raise ValueError('Malformed interactive choice')
        return
    raise ValueError('Only supported inbound message opens mock window')


class OfflineMetaContactEligibility:
    """No PII in SQLite: keyed contact digests, audit fingerprints, UTC times."""

    def __init__(self, inbox: WhatsAppEncryptedIngress):
        if type(inbox) is not WhatsAppEncryptedIngress:
            raise TypeError('Offline encrypted inbox required')
        self.inbox=inbox
        with inbox._connection() as db:
            db.execute('''CREATE TABLE IF NOT EXISTS meta_offline_contact_consent (
                clinic_id TEXT NOT NULL,contact_digest TEXT NOT NULL,
                allowed INTEGER NOT NULL CHECK(allowed IN (0,1)),
                attestation_sha256 TEXT NOT NULL,updated_at TEXT NOT NULL,
                PRIMARY KEY(clinic_id,contact_digest))''')
            db.execute('''CREATE TABLE IF NOT EXISTS meta_offline_contact_window (
                clinic_id TEXT NOT NULL,contact_digest TEXT NOT NULL,
                last_inbound_at TEXT NOT NULL,last_event_ref TEXT NOT NULL,
                PRIMARY KEY(clinic_id,contact_digest))''')

    def _contact(self, clinic, recipient):
        if type(clinic) is not str or clinic not in self.inbox._routes:
            raise PermissionError('Unknown WhatsApp clinic')
        if type(recipient) is not str or not _PHONE.fullmatch(recipient):
            raise ValueError('Invalid WhatsApp recipient')
        return hmac.new(self.inbox._index_key,
            b'nexus-contact-window-v1\0'+clinic.encode()+b'\0'+
            recipient.encode(),sha256).hexdigest()

    @staticmethod
    def _fingerprint(value):
        if type(value) is not str or not _DIGEST.fullmatch(value):
            raise ValueError('SHA-256 evidence fingerprint required')

    def attest_opt_in(self, *, clinic_id: str, recipient: str,
                      evidence_sha256: str, authorized_local_operator: bool,
                      now: datetime, allowed: bool = True) -> dict:
        """Trusted LOCAL FICTIONAL provisioning. Never a production consent API.

        A stored claim is not legal proof; a future authenticated consent
        service must replace this method before any real send.
        """
        _ensure_aware(now)
        if authorized_local_operator is not True or type(allowed) is not bool:
            raise PermissionError('Explicit trusted local attestation required')
        self._fingerprint(evidence_sha256)
        key=self._contact(clinic_id,recipient)
        with self.inbox._write() as db:
            row=db.execute('''SELECT allowed,attestation_sha256,updated_at
                FROM meta_offline_contact_consent WHERE clinic_id=?
                AND contact_digest=?''',(clinic_id,key)).fetchone()
            if row:
                old_allowed,old_evidence,old_time=row
                last=datetime.fromisoformat(old_time)
                stamp=now.astimezone(timezone.utc)
                if stamp<last:
                    raise PermissionError('Consent history must be monotonic')
                if stamp==last:
                    # Retries of the SAME local attestation are idempotent.
                    # Different evidence or decisions at an identical instant
                    # are unordered: do not allow re-enabling after revocation.
                    if (old_allowed!=int(allowed) or
                            not hmac.compare_digest(old_evidence,evidence_sha256)):
                        raise PermissionError('Conflicting consent at same timestamp')
                    return {
                        'clinic_id':clinic_id,'consent_claim_recorded':True,
                        'contact_authorized_in_offline_fixture':allowed,
                        'consent_independently_verified':False,
                        'messages_sent':0,'production_ready':False,
                    }
            db.execute('''INSERT INTO meta_offline_contact_consent
                (clinic_id,contact_digest,allowed,attestation_sha256,updated_at)
                VALUES (?,?,?,?,?)
                ON CONFLICT(clinic_id,contact_digest) DO UPDATE SET
                allowed=excluded.allowed,
                attestation_sha256=excluded.attestation_sha256,
                updated_at=excluded.updated_at''',
                (clinic_id,key,int(allowed),evidence_sha256,
                 now.astimezone(timezone.utc).isoformat()))
        return {
            'clinic_id':clinic_id,'consent_claim_recorded':True,
            'contact_authorized_in_offline_fixture':allowed,
            'consent_independently_verified':False,
            'messages_sent':0,'production_ready':False,
        }

    def record_signed_inbound(self, raw: bytes, signature: str, *,
                              now: datetime) -> dict:
        """Preserve HMAC-verified inbound then derive service window in DB.

        Status callbacks never create windows. A signed inbound message from
        Meta proves receipt by the configured phone, NOT real patient identity.
        """
        _ensure_aware(now)
        verified=self.inbox.persist_signed(raw,signature,now=now)
        clinic=verified['clinic_id']
        events=self.inbox._items(raw,clinic)
        parsed=[]
        for ref,_digest,kind,canonical in events:
            if kind!='message':
                raise ValueError('Delivery status cannot open reply window')
            doc=json.loads(canonical)
            event=doc['entry'][0]['changes'][0]['value']['messages'][0]
            _validate_window_message(event)
            contact=self._contact(clinic,event.get('from'))
            timestamp=event.get('timestamp')
            if (type(timestamp) is not str or not
                    re.fullmatch(r'[0-9]{10,11}',timestamp)):
                raise ValueError('Invalid signed inbound timestamp')
            try:
                inbound=datetime.fromtimestamp(int(timestamp),tz=timezone.utc)
            except (OverflowError,ValueError,OSError):
                raise ValueError('Invalid signed inbound time') from None
            age=now.astimezone(timezone.utc)-inbound
            if age < -_SKEW or age >= _WINDOW:
                raise PermissionError('Inbound outside safe customer-service window')
            parsed.append((contact,inbound.isoformat(),ref))
        with self.inbox._write() as db:
            for contact,stamp,ref in parsed:
                old=db.execute('''SELECT last_inbound_at FROM meta_offline_contact_window
                    WHERE clinic_id=? AND contact_digest=?''',
                    (clinic,contact)).fetchone()
                if old is not None and old[0]>=stamp:
                    continue
                db.execute('''INSERT INTO meta_offline_contact_window
                    (clinic_id,contact_digest,last_inbound_at,last_event_ref)
                    VALUES (?,?,?,?)
                    ON CONFLICT(clinic_id,contact_digest) DO UPDATE SET
                    last_inbound_at=excluded.last_inbound_at,
                    last_event_ref=excluded.last_event_ref''',
                    (clinic,contact,stamp,ref))
        return {
            'clinic_id':clinic,
            'signed_inbound_windows_recorded':len(parsed),
            'message_replies_sent':0,
            'patient_identity_independently_verified':False,
            'consent_independently_verified':False,
            'send_authorized':False,
            'preproduction_only':True,
        }

    def _check(self, clinic_id, recipient, *, now):
        _ensure_aware(now)
        contact=self._contact(clinic_id,recipient)
        with self.inbox._connection() as db:
            consent=db.execute('''SELECT allowed,updated_at FROM meta_offline_contact_consent
                WHERE clinic_id=? AND contact_digest=?''',
                (clinic_id,contact)).fetchone()
            window=db.execute('''SELECT last_inbound_at FROM meta_offline_contact_window
                WHERE clinic_id=? AND contact_digest=?''',
                (clinic_id,contact)).fetchone()
        if consent is None or consent[0]!=1:
            raise PermissionError('Opt-in missing or revoked')
        # A future-dated local attestation cannot authorize an earlier draft.
        # No real identity or legal consent is inferred from this sandbox check.
        if datetime.fromisoformat(consent[1])>now.astimezone(timezone.utc):
            raise PermissionError('Opt-in attestation not yet effective')
        if window is None:
            raise PermissionError('No verified signed inbound window')
        inbound=datetime.fromisoformat(window[0])
        age=now.astimezone(timezone.utc)-inbound
        if age < -_SKEW or age>=_WINDOW:
            raise PermissionError('WhatsApp customer-service window expired')
        return inbound

    def prepare_interactive(self, *, builder: MetaCloudInteractiveBuilder,
                            recipient: str, question: str, choices,
                            now: datetime, page: int = 0):
        """Draft only. Uses window from durable signed inbound, not user input."""
        if type(builder) is not MetaCloudInteractiveBuilder:
            raise TypeError('Cloud builder required')
        if builder.clinic_id not in self.inbox._routes:
            raise PermissionError('Unknown clinic')
        if builder.phone_number_id!=self.inbox._routes[builder.clinic_id]:
            raise PermissionError('WhatsApp destination/tenant binding mismatch')
        inbound=self._check(builder.clinic_id,recipient,now=now)
        return builder.prepare(
            recipient=recipient,question=question,choices=choices,
            now=now,last_verified_inbound_at=inbound,
            contact_authorized=True,page=page)
