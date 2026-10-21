"""Durable first-reply deduplication for signed NEXUS *fictional* menus.

This local SQLite register permits at most one distinct accepted reply for each
signed menu token. It does NOT deliver a WhatsApp reply, reserve a slot, make a
booking, implement real user authentication or offer cross-database guarantees.
Only the clinic ID and keyed digests are persisted, never raw tokens, contacts,
reply IDs, patient details or clinical messages.
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime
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
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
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

    def count(self, *, clinic_id: str) -> int:
        if not isinstance(clinic_id, str) or not _ID.fullmatch(clinic_id):
            raise ValueError("Clínica inválida")
        with self._db() as db:
            return db.execute(
                "SELECT COUNT(*) FROM nexus_demo_menu_replies WHERE clinic_id=?",
                (clinic_id,)).fetchone()[0]
