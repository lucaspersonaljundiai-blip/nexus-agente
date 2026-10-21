"""Durable first-reply deduplication for signed NEXUS *fictional* menus.

This local SQLite register permits at most one distinct accepted reply for each
signed menu token. It does NOT deliver a WhatsApp reply, reserve a slot, make a
booking, implement real user authentication or offer cross-database guarantees.
Only the clinic ID and keyed digests are persisted, never raw tokens, contacts,
reply IDs, patient details or clinical messages.
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import base64
import json
from pathlib import Path
import hashlib
import hmac
import re
import sqlite3

from .interactive_menu_context import validate_menu_context

_ID = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")


class DemoMenuReplyLedger:
    """Durable local acknowledgement of first reply, no outward side effects."""

    def __init__(self, db_path: str | Path, *, digest_key: bytes):
        if not isinstance(digest_key, bytes) or len(digest_key) < 32:
            raise ValueError("Chave de pseudonimização insuficiente")
        self._key = digest_key
        self.path = Path(db_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._db() as db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS nexus_demo_menu_replies (
                    clinic_id TEXT NOT NULL,
                    token_digest TEXT NOT NULL,
                    reply_digest TEXT NOT NULL,
                    recorded_at TEXT NOT NULL,
                    PRIMARY KEY(clinic_id, token_digest)
                )
            """)

        with self._db() as db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS nexus_demo_menu_active (
                    clinic_id TEXT NOT NULL,
                    contact_digest TEXT NOT NULL,
                    token_digest TEXT NOT NULL,
                    issued_at TEXT NOT NULL,
                    PRIMARY KEY(clinic_id, contact_digest)
                )
            """)
            db.execute("""
                CREATE TABLE IF NOT EXISTS nexus_demo_menu_generations (
                    clinic_id TEXT NOT NULL,
                    token_digest TEXT NOT NULL,
                    contact_digest TEXT NOT NULL,
                    PRIMARY KEY(clinic_id, token_digest)
                )
            """)

    @contextmanager
    def _db(self):
        db = sqlite3.connect(str(self.path), timeout=15, isolation_level=None)
        try:
            db.execute("PRAGMA busy_timeout=15000")
            yield db
        finally:
            db.close()

    def _digest(self, domain: str, clinic_id: str, value: str) -> str:
        return hmac.new(self._key, (domain + "\0" + clinic_id + "\0" + value).encode(),
                        hashlib.sha256).hexdigest()

    def receive_demo_reply(self, *, token: str, menu: dict, reply_id: str,
                           clinic_id: str, contact_reference: str, now: datetime,
                           signing_secret: bytes) -> dict:
        """Validate before BEGIN IMMEDIATE; commit only a keyed first-click receipt.

        Repeating the same reply is a harmless duplicate; a different reply
        for the same signed token is rejected, even across process restarts.
        No actual menu reply is sent and no calendar operation is performed.
        """
        if not isinstance(clinic_id, str) or not _ID.fullmatch(clinic_id):
            raise ValueError("Clínica inválida")
        selected = validate_menu_context(
            token, menu, reply_id, clinic_id=clinic_id,
            contact_reference=contact_reference, now=now, secret=signing_secret)
        token_digest = self._digest("token", clinic_id, token)
        reply_digest = self._digest("reply", clinic_id, reply_id)
        contact_digest = self._digest("contact", clinic_id, contact_reference)
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                # A caller using this legacy endpoint must NOT bypass an active
                # newer menu. Keep the generation check and receipt in the SAME
                # transaction to close the concurrent supersession race.
                active = db.execute(
                    "SELECT token_digest FROM nexus_demo_menu_active "
                    "WHERE clinic_id=? AND contact_digest=?",
                    (clinic_id, contact_digest)).fetchone()
                if active is not None and not hmac.compare_digest(active[0], token_digest):
                    raise PermissionError("Enquete antiga substituída por outra ativa")
                previous = db.execute(
                    "SELECT reply_digest FROM nexus_demo_menu_replies "
                    "WHERE clinic_id=? AND token_digest=?",
                    (clinic_id, token_digest)).fetchone()
                if previous is None:
                    db.execute(
                        "INSERT INTO nexus_demo_menu_replies VALUES (?,?,?,?)",
                        (clinic_id, token_digest, reply_digest, now.isoformat()))
                    duplicate = False
                elif hmac.compare_digest(previous[0], reply_digest):
                    duplicate = True
                else:
                    raise PermissionError("Enquete já recebeu outra resposta")
                db.commit()
            except Exception:
                db.rollback()
                raise
        return {
            "action": selected["action"],
            "choice_id": selected["choice_id"],
            "page": selected["page"],
            "requires_second_click": selected["requires_second_click"],
            "first_reply_registered": not duplicate,
            "identical_replay_detected": duplicate,
            "different_reply_rejected_by_ledger": True,
            "one_distinct_reply_per_token_locally": True,
            "provider_messages_sent": 0,
            "appointments_booked": 0,
            "billable_patients": 0,
            "local_sandbox_only": True,
            "external_delivery_guaranteed": False,
        }

    def activate_demo_menu(self, *, token: str, menu: dict, clinic_id: str,
                           contact_reference: str, now: datetime,
                           signing_secret: bytes) -> dict:
        """Activate only the latest signed menu for a fictional clinic/contact.

        An older already activated menu cannot be activated again, even after
        restarting SQLite. This is a local-only policy; production requires
        durable authenticated issuance and coordination across services.
        """
        if not isinstance(clinic_id, str) or not _ID.fullmatch(clinic_id):
            raise ValueError("Clínica inválida")
        if not isinstance(menu, dict) or not isinstance(menu.get("choice_ids"), list):
            raise ValueError("Menu inválido")
        choices = menu["choice_ids"]
        if not choices:
            raise ValueError("Menu sem opções")
        # Complete token signature, clinic/contact, expiry, and menu binding are
        # validated before any database transaction starts.
        validate_menu_context(token, menu, choices[0], clinic_id=clinic_id,
                              contact_reference=contact_reference, now=now,
                              secret=signing_secret)
        raw_token = token.split(".", 1)[0]
        body = json.loads(base64.urlsafe_b64decode(
            raw_token + "=" * (-len(raw_token) % 4)))
        issued = datetime.fromisoformat(body["issued"]).astimezone(timezone.utc).isoformat()
        contact = self._digest("contact", clinic_id, contact_reference)
        digest = self._digest("token", clinic_id, token)
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                current = db.execute(
                    "SELECT token_digest, issued_at FROM nexus_demo_menu_active "
                    "WHERE clinic_id=? AND contact_digest=?",
                    (clinic_id, contact)).fetchone()
                if current is not None and hmac.compare_digest(current[0], digest):
                    db.commit()
                    return {"activated": False, "already_active": True,
                            "supersedes_previous": False, "local_sandbox_only": True,
                            "outbound_messages_sent": 0}
                seen = db.execute(
                    "SELECT contact_digest FROM nexus_demo_menu_generations "
                    "WHERE clinic_id=? AND token_digest=?",
                    (clinic_id, digest)).fetchone()
                if seen is not None:
                    raise PermissionError("Enquete antiga não pode voltar a ser ativa")
                # Two different tokens with identical issue instants have
                # no trustworthy temporal order. Reject the replacement rather
                # than allowing arrival order to revive an older selection.
                # Re-activating the exact active token is handled above.
                if current is not None and issued <= current[1]:
                    raise ValueError("Nova enquete não é posterior à ativa")
                # An old token used through the legacy local API must never be
                # later adopted as a fresh generation.
                previous_reply = db.execute(
                    "SELECT 1 FROM nexus_demo_menu_replies "
                    "WHERE clinic_id=? AND token_digest=?", (clinic_id, digest)).fetchone()
                if previous_reply:
                    raise PermissionError("Enquete anteriormente respondida")
                db.execute(
                    "INSERT INTO nexus_demo_menu_generations VALUES (?,?,?)",
                    (clinic_id, digest, contact))
                db.execute(
                    "INSERT INTO nexus_demo_menu_active VALUES (?,?,?,?) "
                    "ON CONFLICT(clinic_id,contact_digest) DO UPDATE SET "
                    "token_digest=excluded.token_digest, issued_at=excluded.issued_at",
                    (clinic_id, contact, digest, issued))
                db.commit()
                return {"activated": True, "already_active": False,
                        "supersedes_previous": current is not None,
                        "local_sandbox_only": True, "outbound_messages_sent": 0}
            except Exception:
                db.rollback()
                raise

    def receive_active_demo_reply(self, *, token: str, menu: dict,
                                  reply_id: str, clinic_id: str,
                                  contact_reference: str, now: datetime,
                                  signing_secret: bytes) -> dict:
        """Accept a reply only while its token is the currently active menu.

        Checks active generation and reply receipt within one SQLite transaction
        so a concurrent menu replacement cannot sneak a stale reply through.
        """
        if not isinstance(clinic_id, str) or not _ID.fullmatch(clinic_id):
            raise ValueError("Clínica inválida")
        chosen = validate_menu_context(
            token, menu, reply_id, clinic_id=clinic_id,
            contact_reference=contact_reference, now=now, secret=signing_secret)
        contact = self._digest("contact", clinic_id, contact_reference)
        digest = self._digest("token", clinic_id, token)
        reply_digest = self._digest("reply", clinic_id, reply_id)
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                active = db.execute(
                    "SELECT token_digest FROM nexus_demo_menu_active "
                    "WHERE clinic_id=? AND contact_digest=?", (clinic_id, contact)).fetchone()
                if active is None or not hmac.compare_digest(active[0], digest):
                    raise PermissionError("Enquete não está ativa para o contato")
                old = db.execute(
                    "SELECT reply_digest FROM nexus_demo_menu_replies "
                    "WHERE clinic_id=? AND token_digest=?", (clinic_id, digest)).fetchone()
                if old is None:
                    db.execute(
                        "INSERT INTO nexus_demo_menu_replies VALUES (?,?,?,?)",
                        (clinic_id, digest, reply_digest, now.isoformat()))
                    duplicate = False
                elif hmac.compare_digest(old[0], reply_digest):
                    duplicate = True
                else:
                    raise PermissionError("Outra resposta já foi registrada")
                db.commit()
            except Exception:
                db.rollback()
                raise
        return {"action": chosen["action"], "choice_id": chosen["choice_id"],
                "page": chosen["page"],
                "requires_second_click": chosen["requires_second_click"],
                "first_reply_registered": not duplicate,
                "identical_replay_detected": duplicate,
                "active_menu_checked_atomically": True,
                "appointments_booked": 0, "provider_messages_sent": 0,
                "billable_patients": 0, "local_sandbox_only": True}

    def count(self, *, clinic_id: str) -> int:
        if not isinstance(clinic_id, str) or not _ID.fullmatch(clinic_id):
            raise ValueError("Clínica inválida")
        with self._db() as db:
            return db.execute(
                "SELECT COUNT(*) FROM nexus_demo_menu_replies WHERE clinic_id=?",
                (clinic_id,)).fetchone()[0]
