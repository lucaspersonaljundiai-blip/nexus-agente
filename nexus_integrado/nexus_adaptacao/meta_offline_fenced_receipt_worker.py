"""Atomic OFFLINE Meta receipt -> active poll -> worker-lease finalization.

LOCAL REHEARSAL ONLY. Never makes HTTP requests, sends WhatsApp, ACKs a live
webhook, authenticates an actual human or authorizes a production dispatch.
The "worker MAC" is a fictional assertion of the local test harness, not a
Meta response signature. Real outbound receipt trust must come from a
separately authenticated HTTP worker with strict custody of credentials.
"""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import hmac
import re

from .interactive_menu_context import validate_menu_context
from .meta_cloud_interactive_draft import CloudInteractiveDraft, inspect_meta_acceptance
from .meta_offline_outbound_attempt import (
    OfflineMetaOutboundAttemptGate, OfflineMetaOutboundLease,
)
from .rules import _ensure_aware

_WAMID=re.compile(r"wamid\.[A-Za-z0-9_.:/+=-]{4,512}\Z")
_HASH=re.compile(r"[0-9a-f]{64}\Z")


class OfflineMetaFencedReceiptWorker:
    """One SQLite transaction connects the fake Meta receipt to its poll.

    Unlike the legacy fixture path, a valid unexpired one-use outbound lease
    must be held. Nothing can "send" from here: no network transport exists.
    """

    def __init__(self, gate: OfflineMetaOutboundAttemptGate):
        if type(gate) is not OfflineMetaOutboundAttemptGate:
            raise TypeError("Offline outbound attempt gate required")
        self._gate=gate

    def observe_mock_acceptance(self, *, lease: OfflineMetaOutboundLease,
                                intent_id: str, recipient: str, token: str,
                                menu: dict, draft: CloudInteractiveDraft,
                                raw_response: bytes, local_worker_mac: str,
                                now: datetime) -> dict:
        """Commit a *fictional* acceptance only while its worker lease is held.

        Token authentication, payload verification and provider receipt parsing
        happen before the lock; all durable checks are repeated under one
        BEGIN IMMEDIATE for every related table.
        """
        if type(lease) is not OfflineMetaOutboundLease:
            raise TypeError("One-use mock worker lease required")
        _ensure_aware(now)
        gate=self._gate
        receipts=gate.receipts
        bridge=receipts.bridge
        clinic=lease.clinic_id
        if (type(clinic) is not str or clinic not in gate._allowed
                or type(lease.intent_digest) is not str
                or not _HASH.fullmatch(lease.intent_digest)
                or type(lease.worker_digest) is not str
                or not _HASH.fullmatch(lease.worker_digest)
                or type(lease.secret) is not str or len(lease.secret)<32
                or type(lease.generation) is not int or lease.generation!=1
                or type(lease.deadline) is not datetime
                or lease.deadline.tzinfo is None
                or lease.deadline.utcoffset() is None):
            raise PermissionError("Invalid or unconfigured synthetic worker")
        if (type(local_worker_mac) is not str
                or not _HASH.fullmatch(local_worker_mac)
                or type(raw_response) is not bytes
                or not 0<len(raw_response)<=4096):
            raise PermissionError("Untrusted local mock acceptance")
        if (type(recipient) is not str or type(token) is not str
                or type(menu) is not dict
                or type(draft) is not CloudInteractiveDraft
                or draft.clinic_id!=clinic
                or draft.phone_number_id!=bridge._routes[clinic]
                or recipient!=draft.recipient):
            raise PermissionError("Receipt/poll belongs to another clinic or contact")
        receipts._match_draft_menu(draft,menu)
        choices=menu.get("choice_ids")
        if type(choices) is not list or not choices:
            raise ValueError("Missing signed poll choices")
        validate_menu_context(token,menu,choices[0],
            clinic_id=clinic,contact_reference=recipient,
            now=now,secret=bridge._signing_secret)
        issued,expires=bridge._times(token)
        utc=now.astimezone(timezone.utc)
        deadline=lease.deadline.astimezone(timezone.utc)
        if utc>=datetime.fromisoformat(
                draft.recipient_window_expires_at).astimezone(timezone.utc):
            raise PermissionError("Expired mock customer-service window")
        if not issued<=utc<expires:
            raise PermissionError("Expired synthetic menu")
        intent_digest=gate._intent(clinic,intent_id)
        if not hmac.compare_digest(intent_digest,lease.intent_digest):
            raise PermissionError("Lease belongs to a different mock intent")
        payload_digest=receipts._digest("payload",clinic,draft.json_body())
        attestation=b"\0".join((
            b"nexus-meta-worker-fixture-v1",clinic.encode(),
            intent_id.encode(),payload_digest.encode(),raw_response))
        expected=hmac.new(receipts._worker_key,attestation,hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected,local_worker_mac):
            raise PermissionError("Invalid local mock HTTP worker attestation")
        receipt=inspect_meta_acceptance(raw_response,expected_recipient=recipient)
        provider_id=receipt["provider_message_id"]
        if not _WAMID.fullmatch(provider_id):
            raise ValueError("Invalid provider fixture ID")
        ledger=bridge.ledger
        token_digest=ledger._digest("token",clinic,token)
        contact_digest=ledger._digest("contact",clinic,recipient)
        provider_digest=bridge._digest("outbound",clinic,provider_id)
        receipt_digest=receipts._digest("receipt",clinic,raw_response)
        wamid_digest=receipts._digest("provider",clinic,provider_id)
        lease_digest=gate._digest(clinic,"lease",lease.secret)
        with ledger._db() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                work=db.execute("""SELECT state,worker_digest,lease_digest,expires_at
                    FROM nexus_meta_mock_outbound_work
                    WHERE clinic_id=? AND intent_digest=?""",
                    (clinic,intent_digest)).fetchone()
                if (work is None or work[0]!="leased"
                        or not hmac.compare_digest(work[1],lease.worker_digest)
                        or not hmac.compare_digest(work[2],lease_digest)
                        or datetime.fromisoformat(work[3])!=deadline):
                    raise PermissionError("Mock worker lease invalid or consumed")
                if utc>=deadline:
                    # Deliberate persistent quarantine, never a second attempt.
                    db.execute("""UPDATE nexus_meta_mock_outbound_work
                        SET state='review_required',
                        review_reason='lease_expired_during_receipt',
                        lease_digest='',changed_at=?
                        WHERE clinic_id=? AND intent_digest=?""",
                        (utc.isoformat(),clinic,intent_digest))
                    db.commit()
                    return self._result(review=True)
                intent=db.execute("""SELECT token_digest,contact_digest,
                    payload_digest,state FROM nexus_meta_mock_outbound_intent
                    WHERE clinic_id=? AND intent_digest=?""",
                    (clinic,intent_digest)).fetchone()
                if (intent is None or intent[3]!="prepared"
                        or any(not hmac.compare_digest(a,b)
                               for a,b in zip(intent[:3],
                               (token_digest,contact_digest,payload_digest)))):
                    raise PermissionError("Intent changed or already completed")
                # Neither old receipts nor already responded menus can claim
                # a new provider message. Same token cannot be bound twice.
                previous=db.execute("""SELECT intent_digest FROM
                    nexus_meta_mock_outbound_intent
                    WHERE clinic_id=? AND accepted_wamid_digest=?""",
                    (clinic,wamid_digest)).fetchone()
                if previous is not None:
                    raise PermissionError("Provider acceptance already claimed")
                bound=db.execute("""SELECT token_digest,contact_digest FROM
                    nexus_meta_mock_poll_context
                    WHERE clinic_id=? AND outbound_digest=?""",
                    (clinic,provider_digest)).fetchone()
                if bound is not None and (
                        not hmac.compare_digest(bound[0],token_digest)
                        or not hmac.compare_digest(bound[1],contact_digest)):
                    raise PermissionError("Provider context bound elsewhere")
                former=db.execute("""SELECT outbound_digest FROM
                    nexus_meta_mock_poll_context
                    WHERE clinic_id=? AND token_digest=?""",
                    (clinic,token_digest)).fetchone()
                if former is not None and not hmac.compare_digest(
                        former[0],provider_digest):
                    raise PermissionError("Poll bound to another Meta fixture")
                answered=db.execute("""SELECT 1 FROM nexus_demo_menu_replies
                    WHERE clinic_id=? AND token_digest=?""",
                    (clinic,token_digest)).fetchone()
                if answered is not None:
                    raise PermissionError("Poll already responded")
                active=db.execute("""SELECT token_digest,issued_at FROM
                    nexus_demo_menu_active
                    WHERE clinic_id=? AND contact_digest=?""",
                    (clinic,contact_digest)).fetchone()
                seen=db.execute("""SELECT contact_digest FROM
                    nexus_demo_menu_generations
                    WHERE clinic_id=? AND token_digest=?""",
                    (clinic,token_digest)).fetchone()
                if seen is not None and not hmac.compare_digest(
                        seen[0],contact_digest):
                    raise PermissionError("Poll generation belongs to another contact")
                if active is None or not hmac.compare_digest(
                        active[0],token_digest):
                    if seen is not None:
                        raise PermissionError("Superseded menu cannot be revived")
                    if active is not None and issued.isoformat()<=active[1]:
                        raise PermissionError("New menu is not newer than active")
                    db.execute("""INSERT INTO nexus_demo_menu_generations
                        VALUES (?,?,?)""",
                        (clinic,token_digest,contact_digest))
                    db.execute("""INSERT INTO nexus_demo_menu_active
                        VALUES (?,?,?,?) ON CONFLICT(clinic_id,contact_digest)
                        DO UPDATE SET token_digest=excluded.token_digest,
                        issued_at=excluded.issued_at""",
                        (clinic,contact_digest,token_digest,issued.isoformat()))
                if bound is None:
                    db.execute("""INSERT INTO nexus_meta_mock_poll_context
                        VALUES (?,?,?,?)""",
                        (clinic,provider_digest,token_digest,contact_digest))
                changed=db.execute("""UPDATE nexus_meta_mock_outbound_intent
                    SET state='accepted',accepted_receipt_digest=?,
                    accepted_wamid_digest=?
                    WHERE clinic_id=? AND intent_digest=? AND state='prepared'""",
                    (receipt_digest,wamid_digest,clinic,intent_digest))
                if changed.rowcount!=1:
                    raise PermissionError("Concurrent intent completion")
                closed=db.execute("""UPDATE nexus_meta_mock_outbound_work
                    SET state='observed_acceptance',
                    lease_digest='',review_reason=NULL,changed_at=?
                    WHERE clinic_id=? AND intent_digest=? AND state='leased'""",
                    (utc.isoformat(),clinic,intent_digest))
                if closed.rowcount!=1:
                    raise PermissionError("Concurrent lease completion")
                db.commit()
            except BaseException:
                db.rollback()
                raise
        return self._result(review=False)

    @staticmethod
    def _result(*,review: bool) -> dict:
        return {"mock_acceptance_correlated_atomically":not review,
                "requires_manual_review":review,
                "provider_acceptance_verified_in_real_world":False,
                "patient_identity_verified":False,
                "provider_ack_allowed":False,
                "auto_retry_authorized":False,
                "messages_sent":0,"appointments_booked":0,
                "preproduction_only":True}
