"""OFFLINE bridge between signed Meta button replies and the active NEXUS menu.

Synthetic fixtures ONLY. No outbound Meta call, HTTPS endpoint, KMS, real
identity attestation or agenda write. Meta transport HMAC does NOT prove the
sender is a particular patient. A provider message ID registered in this mock
is NOT evidence it was sent. Do not acknowledge real Meta POSTs here.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import base64
import hmac
import json
import re

from .demo_menu_reply_ledger import DemoMenuReplyLedger
from .interactive_menu_context import validate_menu_context
from .meta_cloud_inbound_preview import preview_signed_meta_inbound
from .rules import _ensure_aware

_WAMID = re.compile(r"wamid\.[A-Za-z0-9_.:/+=-]{4,512}\Z")
_SENDER = re.compile(r"[0-9]{8,15}\Z")


class OfflineMetaActivePollBridge:
    """Use ONE SQLite ledger for activation, provider binding and first click."""

    def __init__(self, ledger: DemoMenuReplyLedger, *,
                 app_secret: bytes, clinic_phone_ids: dict[str, str],
                 signing_secret: bytes,
                 strict_worker_only: bool=False):
        if type(ledger) is not DemoMenuReplyLedger:
            raise TypeError("Local menu ledger required")
        if (type(app_secret) is not bytes or len(app_secret) < 32 or
                type(signing_secret) is not bytes or len(signing_secret) < 32 or
                app_secret == signing_secret or
                app_secret == ledger._key or signing_secret == ledger._key):
            raise ValueError("Independent strong fixture secrets required")
        if (type(clinic_phone_ids) is not dict or not clinic_phone_ids or
                any(type(clinic) is not str or not clinic or
                    type(phone) is not str or not phone.isdecimal()
                    for clinic, phone in clinic_phone_ids.items()) or
                len(set(clinic_phone_ids.values())) != len(clinic_phone_ids)):
            raise ValueError("Ambiguous mock clinic phone routing")
        if type(strict_worker_only) is not bool:
            raise ValueError("Strict worker setting must be a boolean")
        self._strict_worker_only=strict_worker_only
        self.ledger = ledger
        self._secret = app_secret
        self._signing_secret = signing_secret
        self._routes = dict(clinic_phone_ids)
        with ledger._db() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS nexus_meta_mock_poll_context (
                clinic_id TEXT NOT NULL,
                outbound_digest TEXT NOT NULL,
                token_digest TEXT NOT NULL,
                contact_digest TEXT NOT NULL,
                PRIMARY KEY (clinic_id, outbound_digest),
                UNIQUE (clinic_id, token_digest)
            )""")
            db.execute("""CREATE TABLE IF NOT EXISTS nexus_meta_mock_poll_click (
                clinic_id TEXT NOT NULL,
                inbound_digest TEXT NOT NULL,
                outbound_digest TEXT NOT NULL,
                reply_digest TEXT NOT NULL,
                received_at TEXT NOT NULL,
                PRIMARY KEY (clinic_id, inbound_digest)
            )""")

    def _digest(self, kind: str, clinic: str, value: str) -> str:
        return self.ledger._digest("meta_mock_" + kind, clinic, value)

    @staticmethod
    def _times(token: str):
        # Only call after validate_menu_context has verified the token HMAC.
        encoded = token.rsplit(".", 1)[0]
        claims = json.loads(base64.urlsafe_b64decode(
            encoded + "=" * (-len(encoded) % 4)))
        return (datetime.fromisoformat(claims["issued"]).astimezone(timezone.utc),
                datetime.fromisoformat(claims["expires"]).astimezone(timezone.utc))

    def register_fictional_outbound(self, *, clinic_id: str,
                                   sender_wa_id: str, outbound_wamid: str,
                                   token: str, menu: dict, now: datetime) -> dict:
        """Bind a FAKE outbound identifier to an already signed active menu.

        Strict worker fixtures must register inside the fenced atomic worker,
        never through this legacy test-only bypass.
        """
        if self._strict_worker_only:
            raise PermissionError("Direct mock outbound binding disabled")
        _ensure_aware(now)
        if clinic_id not in self._routes:
            raise PermissionError("Unconfigured clinic")
        if (type(sender_wa_id) is not str or
                not _SENDER.fullmatch(sender_wa_id) or
                type(outbound_wamid) is not str or
                not _WAMID.fullmatch(outbound_wamid)):
            raise ValueError("Invalid fixture contact or outbound ID")
        # Preflight for already-used mock IDs BEFORE changing the active menu.
        # A second check under the write lock still protects against races.
        contact=self.ledger._digest("contact",clinic_id,sender_wa_id)
        digest=self.ledger._digest("token",clinic_id,token)
        outbound=self._digest("outbound",clinic_id,outbound_wamid)
        with self.ledger._db() as db:
            old_provider=db.execute("""SELECT token_digest,contact_digest
                FROM nexus_meta_mock_poll_context
                WHERE clinic_id=? AND outbound_digest=?""",
                (clinic_id,outbound)).fetchone()
            old_menu=db.execute("""SELECT outbound_digest
                FROM nexus_meta_mock_poll_context
                WHERE clinic_id=? AND token_digest=?""",
                (clinic_id,digest)).fetchone()
        if old_provider is not None and not (
            hmac.compare_digest(old_provider[0],digest) and
            hmac.compare_digest(old_provider[1],contact)):
            raise PermissionError("Provider ID already assigned elsewhere")
        if old_menu is not None and not hmac.compare_digest(old_menu[0],outbound):
            raise PermissionError("Menu already assigned another provider ID")
        # The synthetic sender is the contact_reference in the signed token.
        self.ledger.activate_demo_menu(
            token=token, menu=menu, clinic_id=clinic_id,
            contact_reference=sender_wa_id, now=now,
            signing_secret=self._signing_secret)
        with self.ledger._db() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                active=db.execute("""SELECT token_digest
                    FROM nexus_demo_menu_active
                    WHERE clinic_id=? AND contact_digest=?""",
                    (clinic_id,contact)).fetchone()
                if active is None or not hmac.compare_digest(active[0],digest):
                    raise PermissionError("Menu replaced during binding")
                old=db.execute("""SELECT token_digest,contact_digest
                    FROM nexus_meta_mock_poll_context
                    WHERE clinic_id=? AND outbound_digest=?""",
                    (clinic_id,outbound)).fetchone()
                if old is not None:
                    if not (hmac.compare_digest(old[0],digest) and
                            hmac.compare_digest(old[1],contact)):
                        raise PermissionError("Outbound ID already bound elsewhere")
                    registered=False
                else:
                    prior_token=db.execute("""SELECT outbound_digest
                        FROM nexus_meta_mock_poll_context
                        WHERE clinic_id=? AND token_digest=?""",
                        (clinic_id,digest)).fetchone()
                    if prior_token is not None:
                        raise PermissionError("Menu already assigned another provider ID")
                    db.execute("""INSERT INTO nexus_meta_mock_poll_context
                        VALUES (?,?,?,?)""",(clinic_id,outbound,digest,contact))
                    registered=True
                db.commit()
            except BaseException:
                db.rollback()
                raise
        return {"mock_binding_registered":registered,
                "messages_sent":0,"provider_ack_allowed":False,
                "appointments_booked":0,"preproduction_only":True}

    def receive_signed_fictional_reply(self, raw: bytes, signature: str, *,
                                      menu: dict, token: str, now: datetime) -> dict:
        """Signature, exact context, active generation & replay in one local DB."""
        _ensure_aware(now)
        preview=preview_signed_meta_inbound(
            raw,signature,app_secret=self._secret,
            clinic_phone_ids=self._routes)
        if preview.kind not in ("button_reply","list_reply"):
            raise ValueError("Only signed interactive replies allowed")
        if menu.get("kind") != ("button" if preview.kind=="button_reply" else "list"):
            raise ValueError("Choice type does not match displayed menu")
        clinic=preview.clinic_id
        chosen=validate_menu_context(
            token,menu,preview.text_or_choice,clinic_id=clinic,
            contact_reference=preview.sender_wa_id,now=now,
            secret=self._signing_secret)
        issued,expires=self._times(token)
        event_time=datetime.fromtimestamp(preview.timestamp,tz=timezone.utc)
        utc=now.astimezone(timezone.utc)
        if not (issued<=event_time<expires and event_time<=utc+timedelta(seconds=30)):
            raise PermissionError("Reply predates, expires or postdates its menu")
        token_digest=self.ledger._digest("token",clinic,token)
        contact=self.ledger._digest("contact",clinic,preview.sender_wa_id)
        outbound=self._digest("outbound",clinic,preview.outbound_context_id)
        inbound=self._digest("inbound",clinic,preview.message_id)
        reply=self.ledger._digest("reply",clinic,preview.text_or_choice)
        with self.ledger._db() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                active=db.execute("""SELECT token_digest FROM nexus_demo_menu_active
                    WHERE clinic_id=? AND contact_digest=?""",
                    (clinic,contact)).fetchone()
                bound=db.execute("""SELECT token_digest,contact_digest
                    FROM nexus_meta_mock_poll_context
                    WHERE clinic_id=? AND outbound_digest=?""",
                    (clinic,outbound)).fetchone()
                if (active is None or bound is None or
                        not hmac.compare_digest(active[0],token_digest) or
                        not hmac.compare_digest(bound[0],token_digest) or
                        not hmac.compare_digest(bound[1],contact)):
                    raise PermissionError("Click not bound to active provider menu")
                observed=db.execute("""SELECT outbound_digest,reply_digest
                    FROM nexus_meta_mock_poll_click
                    WHERE clinic_id=? AND inbound_digest=?""",
                    (clinic,inbound)).fetchone()
                if observed is not None and not (
                    hmac.compare_digest(observed[0],outbound) and
                    hmac.compare_digest(observed[1],reply)):
                    raise PermissionError("Inbound ID reused with conflicting click")
                previous=db.execute("""SELECT reply_digest FROM nexus_demo_menu_replies
                    WHERE clinic_id=? AND token_digest=?""",
                    (clinic,token_digest)).fetchone()
                if previous is not None and not hmac.compare_digest(previous[0],reply):
                    raise PermissionError("Menu has another recorded choice")
                first=previous is None
                if first:
                    db.execute("""INSERT INTO nexus_demo_menu_replies
                        VALUES (?,?,?,?)""",
                        (clinic,token_digest,reply,utc.isoformat()))
                if observed is None:
                    db.execute("""INSERT INTO nexus_meta_mock_poll_click
                        VALUES (?,?,?,?,?)""",
                        (clinic,inbound,outbound,reply,utc.isoformat()))
                db.commit()
            except BaseException:
                db.rollback()
                raise
        return {"action":chosen["action"],
                "requires_second_click":chosen["requires_second_click"],
                "first_reply_registered":first,
                "identical_or_repeated_choice":not first,
                "active_poll_and_provider_context_checked_atomically":True,
                "identity_independently_verified":False,
                "provider_ack_allowed":False,"messages_sent":0,
                "appointments_booked":0,"preproduction_only":True}
