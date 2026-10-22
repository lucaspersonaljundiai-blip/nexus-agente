"""Offline durable technical inbox for signed Meta-shaped WhatsApp events.

No real network receiver, outbound dispatch, patient mapping, calendar mutation
or billing. A signed callback authenticates Meta's app, NOT a patient. Reject
text/clinical messages instead of silently acknowledging them; preserve only
keyed digests of provider IDs and sender, event type and technical states.

SQLite is suitable for local fault-injection tests, NOT multi-instance Render
or production durability. Do not wire an HTTP 2xx response to this prototype.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import stat

from .integration_envelope import inspect_signed_webhook, _reject_duplicate_json_fields

_ID = re.compile(r"[A-Za-z0-9._:-]{5,240}\Z")
_SENDER = re.compile(r"[0-9]{5,20}\Z")
_CHOICE = re.compile(r"[A-Za-z0-9._:-]{1,160}\Z")
_TS = re.compile(r"[0-9]{10,11}\Z")
_STATES = frozenset({"sent", "delivered", "read", "failed"})
_MAX_EVENTS = 50


class DurableMetaInbox:
    """Technical-only local inbox: atomic batches, dedupe, fenced worker leases."""

    def __init__(self, db_path, *, digest_key: bytes, max_attempts: int = 3):
        path = str(db_path)
        if not path or path == ":memory:" or path.startswith("file:"):
            raise ValueError("A durable local SQLite file path is required")
        if not isinstance(digest_key, bytes) or len(digest_key) < 32:
            raise ValueError("An independent 32+ byte HMAC key is required")
        if type(max_attempts) is not int or not 1 <= max_attempts <= 20:
            raise ValueError("Invalid retry limit")
        self.path = path
        self.key = digest_key
        self.max_attempts = max_attempts

    def _digest(self, *fields: str) -> str:
        joined = "\0".join(fields).encode("utf-8")
        return hmac.new(self.key, joined, hashlib.sha256).hexdigest()

    def _connect(self):
        path = Path(self.path)
        if not path.parent.is_dir():
            raise FileNotFoundError("Inbox parent directory must exist")
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            os.close(fd)
        except FileExistsError:
            pass
        if not stat.S_ISREG(path.stat().st_mode) or stat.S_IMODE(path.stat().st_mode) & 0o077:
            raise PermissionError("Inbox file must be a private regular file")
        db = sqlite3.connect(self.path, timeout=15, isolation_level=None)
        try:
            db.execute("PRAGMA busy_timeout=15000")
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("PRAGMA synchronous=FULL")
            return db
        except Exception:
            db.close()
            raise

    @staticmethod
    def _schema(db):
        db.execute("""CREATE TABLE IF NOT EXISTS meta_technical_inbox (
            event_key TEXT PRIMARY KEY,
            clinic_id TEXT NOT NULL,
            kind TEXT NOT NULL CHECK(kind IN ('status','selection')),
            source_digest TEXT NOT NULL,
            sender_digest TEXT NOT NULL,
            context_digest TEXT NOT NULL,
            choice_digest TEXT NOT NULL,
            delivery_state TEXT NOT NULL,
            event_timestamp INTEGER NOT NULL,
            fingerprint TEXT NOT NULL,
            state TEXT NOT NULL DEFAULT 'queued'
                CHECK(state IN ('queued','leased','done','quarantined')),
            attempts INTEGER NOT NULL DEFAULT 0,
            lease_digest TEXT,
            lease_until INTEGER,
            inserted_at INTEGER NOT NULL
        )""")
        db.execute("""CREATE INDEX IF NOT EXISTS idx_meta_inbox_ready
            ON meta_technical_inbox (clinic_id,state,lease_until,inserted_at)""")

    def _extract(self, raw: bytes, signature: str, *, app_secret: bytes,
                 clinic_phone_ids: dict[str, str]):
        inspected = inspect_signed_webhook(
            raw, signature, app_secret=app_secret, clinic_phone_ids=clinic_phone_ids)
        clinic = inspected["clinic_id"]
        payload = json.loads(raw, object_pairs_hook=_reject_duplicate_json_fields)
        records = []
        for entry in payload["entry"]:
            for change in entry["changes"]:
                value = change["value"]
                has_messages = "messages" in value
                has_statuses = "statuses" in value
                if has_messages == has_statuses:
                    raise ValueError("Mixed or empty webhook batch not supported")
                events = value["messages"] if has_messages else value["statuses"]
                if not isinstance(events, list) or not events:
                    raise ValueError("Missing events")
                for event in events:
                    if type(event) is not dict:
                        raise ValueError("Invalid event")
                    mid, ts = event.get("id"), event.get("timestamp")
                    if (not isinstance(mid, str) or not _ID.fullmatch(mid)
                            or not isinstance(ts, str) or not _TS.fullmatch(ts)):
                        raise ValueError("Invalid event identity")
                    if has_statuses:
                        kind, state = "status", event.get("status")
                        if state not in _STATES:
                            raise ValueError("Unsupported delivery state")
                        sender = context = choice = ""
                        key = self._digest(clinic, kind, mid, state, ts)
                    else:
                        kind, state = "selection", ""
                        if event.get("type") != "interactive":
                            raise ValueError("Patient text/media require separate consentful intake")
                        sender = event.get("from")
                        interactive = event.get("interactive")
                        context_obj = event.get("context")
                        if not isinstance(interactive, dict) or not isinstance(context_obj, dict):
                            raise ValueError("Malformed interactive reply")
                        reply_type = interactive.get("type")
                        if reply_type not in ("button_reply", "list_reply"):
                            raise ValueError("Unsupported interactive reply")
                        reply = interactive.get(reply_type)
                        if not isinstance(reply, dict):
                            raise ValueError("Malformed reply")
                        choice, context = reply.get("id"), context_obj.get("id")
                        if (not isinstance(sender, str) or not _SENDER.fullmatch(sender)
                                or not isinstance(choice, str) or not _CHOICE.fullmatch(choice)
                                or not isinstance(context, str) or not _ID.fullmatch(context)):
                            raise ValueError("Invalid selection references")
                        # One inbound message ID can choose only once, even if
                        # attacker retries same ID with different context/choice.
                        key = self._digest(clinic, kind, mid)
                    fingerprint = self._digest("fingerprint", clinic, kind, mid, ts,
                                               state, sender, context, choice)
                    records.append((key, clinic, kind,
                                    self._digest("source", clinic, mid),
                                    self._digest("sender", clinic, sender) if sender else "",
                                    self._digest("context", clinic, context) if context else "",
                                    self._digest("choice", clinic, choice) if choice else "",
                                    state, int(ts), fingerprint))
                    if len(records) > _MAX_EVENTS:
                        raise ValueError("Too many webhook events")
        if not records:
            raise ValueError("Empty webhook")
        return clinic, records

    def ingest(self, raw: bytes, signature: str, *, app_secret: bytes,
               clinic_phone_ids: dict[str, str], now: int) -> dict:
        """Commit a FULL signed technical batch or reject the entire batch.

        Return is a LOCAL receipt, NOT authorization to return HTTP 200.
        """
        if type(now) is not int or now <= 0:
            raise ValueError("Invalid clock")
        clinic, records = self._extract(raw, signature,
                                        app_secret=app_secret,
                                        clinic_phone_ids=clinic_phone_ids)
        db = self._connect()
        try:
            db.execute("BEGIN IMMEDIATE")
            self._schema(db)
            inserted = duplicate = 0
            for record in records:
                row = db.execute("SELECT fingerprint FROM meta_technical_inbox WHERE event_key=?",
                                 (record[0],)).fetchone()
                if row:
                    if not hmac.compare_digest(row[0], record[-1]):
                        raise ValueError("Provider event identity collision")
                    duplicate += 1
                    continue
                db.execute("""INSERT INTO meta_technical_inbox
                    (event_key,clinic_id,kind,source_digest,sender_digest,context_digest,
                     choice_digest,delivery_state,event_timestamp,fingerprint,inserted_at)
                    VALUES (?,?,?,?,?,?,?,?,?,?,?)""", (*record, now))
                inserted += 1
            db.commit()
            return {"clinic_id": clinic, "queued": inserted, "duplicates": duplicate,
                    "technical_only": True, "http_ack_authorized": False,
                    "messages_sent": 0, "bookings_confirmed": 0}
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def claim(self, clinic_id: str, *, now: int, ttl: int = 60) -> dict | None:
        """Lease one pending technical event; never run a patient workflow."""
        if not isinstance(clinic_id, str) or not clinic_id:
            raise ValueError("Invalid clinic")
        if type(now) is not int or now <= 0 or type(ttl) is not int or not 10 <= ttl <= 3600:
            raise ValueError("Invalid lease clock/ttl")
        db = self._connect()
        try:
            db.execute("BEGIN IMMEDIATE")
            self._schema(db)
            db.execute("""UPDATE meta_technical_inbox SET state='quarantined',
                lease_digest=NULL, lease_until=NULL
                WHERE clinic_id=? AND state='leased' AND lease_until<=?
                    AND attempts>=?""", (clinic_id, now, self.max_attempts))
            row = db.execute("""SELECT event_key,kind,source_digest,sender_digest,
                context_digest,choice_digest,delivery_state,event_timestamp,attempts
                FROM meta_technical_inbox WHERE clinic_id=? AND attempts<? AND
                (state='queued' OR (state='leased' AND lease_until<=?))
                ORDER BY inserted_at,event_key LIMIT 1""",
                (clinic_id, self.max_attempts, now)).fetchone()
            if row is None:
                db.commit()
                return None
            lease = secrets.token_urlsafe(32)
            db.execute("""UPDATE meta_technical_inbox SET state='leased',
                lease_digest=?,lease_until=?,attempts=attempts+1 WHERE event_key=?""",
                (self._digest("lease", lease), now+ttl, row[0]))
            db.commit()
            return {"event_key": row[0], "kind": row[1], "source_digest": row[2],
                    "sender_digest": row[3], "context_digest": row[4],
                    "choice_digest": row[5], "delivery_state": row[6],
                    "event_timestamp": row[7], "attempt": row[8]+1,
                    "lease_token": lease, "technical_only": True}
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def finish(self, clinic_id: str, event_key: str, lease_token: str, *,
               now: int, successful: bool) -> str:
        """Fence old workers; retry failures, quarantine after bounded attempts.

        'done' means technical worker has handled an event, never a booking.
        """
        if (not isinstance(clinic_id, str) or not clinic_id
                or not isinstance(event_key, str) or not event_key
                or not isinstance(lease_token, str) or not lease_token
                or type(now) is not int or now <= 0 or type(successful) is not bool):
            raise ValueError("Invalid acknowledgement")
        db = self._connect()
        try:
            db.execute("BEGIN IMMEDIATE")
            self._schema(db)
            row = db.execute("""SELECT state,lease_digest,lease_until,attempts
                FROM meta_technical_inbox WHERE clinic_id=? AND event_key=?""",
                (clinic_id, event_key)).fetchone()
            if (not row or row[0] != "leased" or row[2] is None or row[2] <= now
                    or not isinstance(row[1], str)
                    or not hmac.compare_digest(row[1], self._digest("lease", lease_token))):
                raise PermissionError("Unknown, expired or superseded worker lease")
            next_state = "done" if successful else ("quarantined" if row[3] >= self.max_attempts else "queued")
            db.execute("""UPDATE meta_technical_inbox SET state=?,lease_digest=NULL,
                lease_until=NULL WHERE clinic_id=? AND event_key=?""",
                (next_state, clinic_id, event_key))
            db.commit()
            return next_state
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def states(self, clinic_id: str) -> dict:
        """Counts only: safe aggregate for a local operator view."""
        db = self._connect()
        try:
            self._schema(db)
            return dict(db.execute("""SELECT state,COUNT(*) FROM meta_technical_inbox
                WHERE clinic_id=? GROUP BY state""", (clinic_id,)).fetchall())
        finally:
            db.close()
