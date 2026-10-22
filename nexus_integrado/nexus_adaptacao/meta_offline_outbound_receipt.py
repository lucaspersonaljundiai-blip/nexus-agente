"""Durable OFFLINE correlation of a fictional Meta HTTP acceptance and a menu.

No HTTP transport, no credentials, no real patient, no production authorization.
A Meta Graph HTTP response is NOT signed by Meta. The proof here is a LOCAL
fixture HMAC simulating a separately trusted HTTP worker; it is not proof of a
real delivery, real Meta acceptance, or actual consent. Never wire this module
to a live sender or publicly exposed webhook.
"""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import hmac
import re

from .meta_cloud_interactive_draft import CloudInteractiveDraft, inspect_meta_acceptance
from .meta_offline_active_poll_bridge import OfflineMetaActivePollBridge
from .interactive_menu_context import validate_menu_context
from .rules import _ensure_aware

_INTENT = re.compile(r"[A-Za-z0-9_.:-]{4,128}\Z")
_HEX = re.compile(r"[0-9a-f]{64}\Z")


class OfflineMetaReceiptReconciliation:
    """Fenced synthetic outbound intent -> mock acceptance -> active poll."""

    def __init__(self, bridge: OfflineMetaActivePollBridge, *,
                 local_worker_proof_key: bytes,
                 strict_worker_only: bool=False):
        if type(bridge) is not OfflineMetaActivePollBridge:
            raise TypeError("Active poll bridge required")
        if (type(local_worker_proof_key) is not bytes or
                len(local_worker_proof_key) < 32 or
                local_worker_proof_key in (
                    bridge._secret,bridge._signing_secret,bridge.ledger._key)):
            raise ValueError("Independent local worker proof key required")
        if (type(strict_worker_only) is not bool or
                strict_worker_only is not bridge._strict_worker_only):
            raise ValueError("Strict worker setting must match poll bridge")
        self._strict_worker_only=strict_worker_only
        self.bridge=bridge
        self._worker_key=local_worker_proof_key
        with bridge.ledger._db() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS nexus_meta_mock_outbound_intent (
                clinic_id TEXT NOT NULL,
                intent_digest TEXT NOT NULL,
                token_digest TEXT NOT NULL,
                contact_digest TEXT NOT NULL,
                payload_digest TEXT NOT NULL,
                state TEXT NOT NULL CHECK (state IN ('prepared','accepted')),
                accepted_receipt_digest TEXT,
                accepted_wamid_digest TEXT,
                recorded_at TEXT NOT NULL,
                PRIMARY KEY(clinic_id,intent_digest),
                UNIQUE(clinic_id,token_digest),
                UNIQUE(clinic_id,accepted_wamid_digest)
            )""")

    def _digest(self, label: str, clinic: str, value: str | bytes) -> str:
        raw=value.encode("utf-8") if type(value) is str else value
        return hmac.new(self.bridge.ledger._key,
                        b"nexus-meta-mock-receipt-v1\0"+label.encode()+
                        b"\0"+clinic.encode()+b"\0"+raw,hashlib.sha256).hexdigest()

    @staticmethod
    def _match_draft_menu(draft: CloudInteractiveDraft, menu: dict) -> None:
        """Byte-level draft identity is stored separately; validate semantics."""
        if (type(draft) is not CloudInteractiveDraft or
                draft.prepared_only is not True or
                draft.ready_for_automatic_send is not False or
                draft.action!="POST" or type(menu) is not dict):
            raise ValueError("Only a prepared synthetic interactive draft is allowed")
        if menu.get("kind")=="button":
            interactive={
                "type":"button","body":{"text":menu["body"]},
                "action":{"buttons":[
                    {"type":"reply","reply":{"id":e["id"],"title":e["title"]}}
                    for e in menu["buttons"]]}
            }
        elif menu.get("kind")=="list":
            interactive={
                "type":"list","body":{"text":menu["body"]},
                "action":{"button":menu["button"],
                          "sections":[{"title":section["title"],
                            "rows":[{"id":row["id"],"title":row["title"]}
                                    for row in section["rows"]]}
                            for section in menu["sections"]]}
            }
        else:
            raise ValueError("Unsupported menu shape")
        expected={
            "messaging_product":"whatsapp","recipient_type":"individual",
            "to":draft.recipient,"type":"interactive","interactive":interactive}
        if draft.payload!=expected:
            raise ValueError("Draft does not match signed displayed menu")
        if not 0<len(draft.json_body())<=16384:
            raise ValueError("Draft exceeds size policy")

    def register_mock_send_intent(self, *, clinic_id: str, intent_id: str,
                                  recipient: str, token: str, menu: dict,
                                  draft: CloudInteractiveDraft,
                                  now: datetime) -> dict:
        """Store digests for a prepared draft, NEVER perform an actual send."""
        _ensure_aware(now)
        if (type(clinic_id) is not str or clinic_id not in self.bridge._routes or
                type(intent_id) is not str or not _INTENT.fullmatch(intent_id)):
            raise ValueError("Unknown clinic or mock intent")
        self._match_draft_menu(draft,menu)
        if (draft.clinic_id!=clinic_id or
                draft.phone_number_id!=self.bridge._routes[clinic_id] or
                type(recipient) is not str or recipient!=draft.recipient):
            raise PermissionError("Draft clinic/channel/contact mismatch")
        if now.astimezone(timezone.utc)>=datetime.fromisoformat(
                draft.recipient_window_expires_at).astimezone(timezone.utc):
            raise PermissionError("Mock draft outside service window")
        choices=menu.get("choice_ids")
        if type(choices) is not list or not choices:
            raise ValueError("Signed menu choices required")
        validate_menu_context(
            token,menu,choices[0],clinic_id=clinic_id,
            contact_reference=recipient,now=now,
            secret=self.bridge._signing_secret)
        identity=self._digest("intent",clinic_id,intent_id)
        token_hash=self.bridge.ledger._digest("token",clinic_id,token)
        contact_hash=self.bridge.ledger._digest("contact",clinic_id,recipient)
        payload_hash=self._digest("payload",clinic_id,draft.json_body())
        with self.bridge.ledger._db() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                previous=db.execute("""SELECT token_digest,contact_digest,
                    payload_digest FROM nexus_meta_mock_outbound_intent
                    WHERE clinic_id=? AND intent_digest=?""",
                    (clinic_id,identity)).fetchone()
                if previous:
                    if any(not hmac.compare_digest(a,b) for a,b in zip(
                            previous,(token_hash,contact_hash,payload_hash))):
                        raise PermissionError("Mock send intent collision")
                    added=False
                else:
                    used=db.execute("""SELECT intent_digest FROM
                        nexus_meta_mock_outbound_intent
                        WHERE clinic_id=? AND token_digest=?""",
                        (clinic_id,token_hash)).fetchone()
                    if used:
                        raise PermissionError("Poll has another registered send intent")
                    db.execute("""INSERT INTO nexus_meta_mock_outbound_intent
                        (clinic_id,intent_digest,token_digest,contact_digest,
                         payload_digest,state,recorded_at)
                        VALUES (?,?,?,?,?,'prepared',?)""",
                        (clinic_id,identity,token_hash,contact_hash,
                         payload_hash,now.astimezone(timezone.utc).isoformat()))
                    added=True
                db.commit()
            except BaseException:
                db.rollback()
                raise
        return {"mock_intent_registered":added,"provider_acceptance":False,
                "messages_sent":0,"appointments_booked":0,
                "production_ready":False,"preproduction_only":True}

    def record_trusted_mock_acceptance(self, *, clinic_id: str, intent_id: str,
                                       recipient: str, token: str, menu: dict,
                                       draft: CloudInteractiveDraft,
                                       raw_response: bytes, local_worker_mac: str,
                                       now: datetime) -> dict:
        """Attested response *fixture*, never a credential or Meta proof.

        MAC is an operator-local synthetic assertion over the exact response
        bytes, intent, clinic and prepared payload. No public API exposes it.
        """
        if self._strict_worker_only:
            raise PermissionError("Legacy receipt registration disabled: use fenced worker")
        _ensure_aware(now)
        if (type(clinic_id) is not str or clinic_id not in self.bridge._routes or
                type(intent_id) is not str or not _INTENT.fullmatch(intent_id)):
            raise ValueError("Unknown clinic or intent")
        if type(local_worker_mac) is not str or not _HEX.fullmatch(local_worker_mac):
            raise PermissionError("Missing trusted mock response attestation")
        if type(raw_response) is not bytes or not 0<len(raw_response)<=4096:
            raise ValueError("Invalid response bytes")
        self._match_draft_menu(draft,menu)
        if (draft.clinic_id!=clinic_id or
                draft.phone_number_id!=self.bridge._routes[clinic_id] or
                draft.recipient!=recipient):
            raise PermissionError("Different clinic or recipient")
        body=draft.json_body()
        payload_hash=self._digest("payload",clinic_id,body)
        signed=b"\0".join((
            b"nexus-meta-worker-fixture-v1",clinic_id.encode(),
            intent_id.encode(),payload_hash.encode(),raw_response))
        expected=hmac.new(self._worker_key,signed,hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected,local_worker_mac):
            raise PermissionError("Unauthenticated mock HTTP response")
        receipt=inspect_meta_acceptance(raw_response,expected_recipient=recipient)
        wamid=receipt["provider_message_id"]
        # Strictly re-check the intent, token and destination before any change.
        identity=self._digest("intent",clinic_id,intent_id)
        token_hash=self.bridge.ledger._digest("token",clinic_id,token)
        contact_hash=self.bridge.ledger._digest("contact",clinic_id,recipient)
        receipt_hash=self._digest("receipt",clinic_id,raw_response)
        provider_hash=self._digest("provider",clinic_id,wamid)
        with self.bridge.ledger._db() as db:
            row=db.execute("""SELECT token_digest,contact_digest,payload_digest,
                state,accepted_receipt_digest,accepted_wamid_digest
                FROM nexus_meta_mock_outbound_intent
                WHERE clinic_id=? AND intent_digest=?""",
                (clinic_id,identity)).fetchone()
        if row is None or any(not hmac.compare_digest(a,b) for a,b in zip(
                row[:3],(token_hash,contact_hash,payload_hash))):
            raise PermissionError("Missing or mismatched durable mock send intent")
        if row[3]=="accepted":
            if not (hmac.compare_digest(row[4],receipt_hash) and
                    hmac.compare_digest(row[5],provider_hash)):
                raise PermissionError("Conflicting Meta fixture receipt")
            return self._result(False,True)
        # This method may be called by a local test with an invented MAC.
        # It still does not mean Meta accepted anything in the real world.
        bridge_report=self.bridge.register_fictional_outbound(
            clinic_id=clinic_id,sender_wa_id=recipient,
            outbound_wamid=wamid,token=token,menu=menu,now=now)
        with self.bridge.ledger._db() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                live=db.execute("""SELECT token_digest,contact_digest,
                    payload_digest,state,accepted_receipt_digest,accepted_wamid_digest
                    FROM nexus_meta_mock_outbound_intent
                    WHERE clinic_id=? AND intent_digest=?""",
                    (clinic_id,identity)).fetchone()
                if live is None or any(not hmac.compare_digest(a,b) for a,b in zip(
                        live[:3],(token_hash,contact_hash,payload_hash))):
                    raise PermissionError("Intent superseded during fixture receipt")
                if live[3]=="accepted":
                    if not (hmac.compare_digest(live[4],receipt_hash) and
                            hmac.compare_digest(live[5],provider_hash)):
                        raise PermissionError("Conflicting concurrent receipt")
                    new=False
                else:
                    db.execute("""UPDATE nexus_meta_mock_outbound_intent
                        SET state='accepted', accepted_receipt_digest=?,
                        accepted_wamid_digest=?
                        WHERE clinic_id=? AND intent_digest=? AND state='prepared'""",
                        (receipt_hash,provider_hash,clinic_id,identity))
                    new=True
                db.commit()
            except BaseException:
                db.rollback()
                raise
        return self._result(new,False)

    @staticmethod
    def _result(added: bool, duplicate: bool) -> dict:
        return {"mock_receipt_correlated":added,
                "identical_mock_receipt_replayed":duplicate,
                "local_worker_fixture_only":True,
                "real_meta_acceptance_verified":False,
                "provider_delivery_confirmed":False,
                "patient_identity_verified":False,
                "provider_ack_allowed":False,
                "messages_sent":0,"appointments_booked":0,
                "production_ready":False,"preproduction_only":True}
