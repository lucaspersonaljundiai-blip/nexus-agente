"""Signed WhatsApp TEST NUMBER inbox, storing only irreversible technical metadata.

LAB ONLY. Accepts only literal 'NEXUS TESTE' text sent to the explicitly
configured Meta test number, and valid Meta delivery statuses. Never stores
message text, patient profiles, raw phone numbers, or complete webhook JSON.
ACK only after a Postgres transaction commits. This is not a patient inbox.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import re
import time

from .integration_envelope import _reject_duplicate_json_fields

# Meta wamid values use Base64-like characters, including terminal "=".
# Keep strict ASCII/length bounds; HMAC signature and clinic routing are checked first.
_ID = re.compile(r"[A-Za-z0-9._:+/=-]{5,240}\Z")
_SENDER = re.compile(r"[0-9]{5,20}\Z")
_TIMESTAMP = re.compile(r"[0-9]{10,11}\Z")
_STATES = frozenset({"sent", "delivered", "read", "failed"})
_MAX_BATCH = 100
_TEST_TEXT = "NEXUS TESTE"


def _parse_test_events(raw: bytes, *, correlate_receipts: bool, clinic_id: str, digest_key: bytes,
                      test_phone_number_id: str,
                      allowed_test_sender: str) -> list[tuple]:
    """Parse only explicitly allowed sandbox events; never return message bodies.

    Caller MUST have verified X-Hub-Signature-256 on the unmodified raw bytes
    and selected a single clinic using inspect_signed_webhook first.
    """
    if not isinstance(digest_key, bytes) or len(digest_key) < 32:
        raise ValueError("Missing independent inbox digest key")
    if not isinstance(clinic_id, str) or not clinic_id:
        raise ValueError("Missing clinic")
    if not isinstance(test_phone_number_id, str) or not test_phone_number_id.isdecimal():
        raise ValueError("Missing test channel")
    if (not isinstance(allowed_test_sender, str) or
            not 5 <= len(allowed_test_sender) <= 20 or
            not allowed_test_sender.isascii() or
            not allowed_test_sender.isdecimal()):
        raise ValueError("Missing authorized test sender")
    if not isinstance(raw, bytes) or not 0 < len(raw) <= 256_000:
        raise ValueError("Invalid body")

    def digest(*parts: str) -> str:
        return hmac.new(digest_key, "\0".join(parts).encode("utf-8"),
                        hashlib.sha256).hexdigest()

    payload = json.loads(raw, object_pairs_hook=_reject_duplicate_json_fields)
    if not isinstance(payload, dict) or payload.get("object") != "whatsapp_business_account":
        raise ValueError("Unexpected envelope")
    entries = payload.get("entry")
    if not isinstance(entries, list) or not 1 <= len(entries) <= 100:
        raise ValueError("Invalid entries")
    rows = []
    for entry in entries:
        if not isinstance(entry, dict) or not isinstance(entry.get("changes"), list):
            raise ValueError("Invalid change")
        for change in entry["changes"]:
            if not isinstance(change, dict) or change.get("field") != "messages":
                raise ValueError("Unexpected field")
            value = change.get("value")
            if not isinstance(value, dict) or value.get("messaging_product") != "whatsapp":
                raise ValueError("Invalid product")
            meta = value.get("metadata")
            if not isinstance(meta, dict) or meta.get("phone_number_id") != test_phone_number_id:
                raise PermissionError("Not the authorized Meta test number")
            messages = value.get("messages", [])
            statuses = value.get("statuses", [])
            if (not isinstance(messages, list) or not isinstance(statuses, list)
                    or bool(messages) == bool(statuses)):
                raise ValueError("Unsupported or mixed batch")
            for event in messages + statuses:
                if not isinstance(event, dict):
                    raise ValueError("Invalid event")
                event_id, timestamp = event.get("id"), event.get("timestamp")
                if not isinstance(event_id, str) or not _ID.fullmatch(event_id):
                    raise ValueError("Invalid event id format")
                if not isinstance(timestamp, str) or not _TIMESTAMP.fullmatch(timestamp):
                    raise ValueError("Invalid event timestamp format")
                if messages:
                    sender = event.get("from")
                    txt = event.get("text")
                    if (event.get("type") != "text" or
                            not isinstance(txt, dict) or txt.get("body") != _TEST_TEXT or
                            not isinstance(sender, str) or not _SENDER.fullmatch(sender)):
                        raise ValueError("Only the explicit NEXUS TESTE message is accepted")
                    if not hmac.compare_digest(sender, allowed_test_sender):
                        raise PermissionError("Unapproved laboratory test sender")
                    kind, state = "message", ""
                    key = digest("key", clinic_id, kind, event_id)
                    sender_digest = digest("sender", clinic_id, sender)
                    fingerprint = digest("fp", clinic_id, kind, event_id,
                                         timestamp, sender, _TEST_TEXT)
                else:
                    state = event.get("status")
                    if state not in _STATES:
                        raise ValueError("Unknown status")
                    recipient = event.get("recipient_id")
                    if (not isinstance(recipient, str) or
                            not _SENDER.fullmatch(recipient)):
                        raise ValueError("Invalid delivery status recipient")
                    # Never persist receipts for an unrelated contact, even
                    # when Meta's signature and the test phone ID are valid.
                    if not hmac.compare_digest(recipient, allowed_test_sender):
                        raise PermissionError("Unapproved delivery recipient")
                    kind, sender_digest = "status", ""
                    key = digest("key", clinic_id, kind, event_id, state, timestamp)
                    fingerprint = digest("fp", clinic_id, kind, event_id,
                                         timestamp, state, recipient)
                row = (clinic_id, key, kind, state, sender_digest, fingerprint, int(timestamp))
                if correlate_receipts:
                    row += (_outbound_provider_digest(digest_key, clinic_id, event_id)
                            if kind == 'status' else None,)
                rows.append(row)
                if len(rows) > _MAX_BATCH:
                    raise ValueError("Oversize batch")
    if not rows:
        raise ValueError("Empty batch")
    return rows


def _outbound_provider_digest(digest_key: bytes, clinic_id: str, provider_id: str) -> str:
    """Existing sandbox outbound domain, not a generic multi-channel identity.

    Same clinic and SAME key custody as the fixed-test sender are mandatory.
    No raw provider ID is returned/persisted. Key rotation breaks old linkage;
    do not reinterpret old hashes or backfill from timestamps.
    """
    return hmac.new(digest_key, ('outbound\0'+clinic_id+'\0'+provider_id).encode('utf-8'),
                    hashlib.sha256).hexdigest()


def parse_test_events(raw: bytes, *, clinic_id: str, digest_key: bytes,
                      test_phone_number_id: str, allowed_test_sender: str) -> list[tuple]:
    """Legacy seven-field API unchanged; caller must authenticate raw bytes first."""
    return _parse_test_events(raw, correlate_receipts=False, clinic_id=clinic_id,
        digest_key=digest_key, test_phone_number_id=test_phone_number_id,
        allowed_test_sender=allowed_test_sender)


_SCHEMA = """CREATE TABLE IF NOT EXISTS nexus_meta_sandbox_events (
    clinic_id TEXT NOT NULL,
    event_key TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('message', 'status')),
    delivery_state TEXT NOT NULL,
    sender_digest TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    event_timestamp BIGINT NOT NULL,
    received_at BIGINT NOT NULL,
    PRIMARY KEY (clinic_id, event_key)
)"""


def persist_test_events(dsn: str, rows: list[tuple], *, now: int | None = None) -> dict:
    """Commit full signed technical batch before authorizing HTTP 200.

    Any database error or identity collision rolls back and must yield HTTP
    503 or 400, never a successful acknowledgment.
    """
    if not isinstance(dsn, str) or not dsn.startswith(("postgres://", "postgresql://")):
        raise ValueError("Missing Postgres database URL")
    if not isinstance(rows, list) or not 1 <= len(rows) <= _MAX_BATCH:
        raise ValueError("Invalid batch")
    if now is None:
        now = int(time.time())
    if type(now) is not int or now <= 0:
        raise ValueError("Invalid clock")
    import psycopg

    inserted = duplicates = 0
    with psycopg.connect(dsn, connect_timeout=5) as conn:
        with conn.cursor() as cur:
            cur.execute(_SCHEMA)
            for row in rows:
                cur.execute("""INSERT INTO nexus_meta_sandbox_events
                    (clinic_id,event_key,kind,delivery_state,sender_digest,
                     fingerprint,event_timestamp,received_at)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s)
                    ON CONFLICT (clinic_id,event_key) DO NOTHING""", (*row, now))
                if cur.rowcount == 1:
                    inserted += 1
                else:
                    cur.execute("""SELECT fingerprint FROM nexus_meta_sandbox_events
                        WHERE clinic_id=%s AND event_key=%s""", (row[0], row[1]))
                    found = cur.fetchone()
                    if not found or not hmac.compare_digest(found[0], row[5]):
                        raise ValueError("Provider message identity collision")
                    duplicates += 1
        # conn.__exit__ commits; a raised exception rolls back the full batch.
    return {"stored": inserted, "duplicates": duplicates,
            "technical_only": True, "ack_authorized": True,
            "patient_content_stored": False, "messages_sent": 0}


def _persist_correlated_test_events(dsn: str, rows: list[tuple], *, now=None) -> dict:
    """Opt-in path: requires preinstalled schema; never DDL or legacy backfill.

    Caller supplies only freshly authenticated/parsed rows. A known duplicate
    with old NULL linkage remains uncorrelated; no UPDATE silently enriches it.
    Every ACK follows transaction commit; uncertain commit raises, not success.
    """
    if type(dsn) is not str or not dsn.startswith(('postgres://', 'postgresql://')):
        raise ValueError('Invalid correlated inbox configuration')
    if type(rows) is not list or not 1 <= len(rows) <= _MAX_BATCH:
        raise ValueError('Invalid correlated inbox rows')
    if now is None:
        now = int(time.time())
    if type(now) is not int or now <= 0:
        raise ValueError('Invalid correlated inbox clock')
    for row in rows:
        if (type(row) is not tuple or len(row) != 8 or
                (row[2] == 'message' and row[7] is not None) or
                (row[2] == 'status' and (type(row[7]) is not str or
                    re.fullmatch(r'[0-9a-f]{64}', row[7]) is None)) or
                row[2] not in ('message', 'status')):
            raise ValueError('Invalid correlated inbox row')
    import psycopg
    inserted = duplicates = legacy_uncorrelated = 0
    with psycopg.connect(dsn, connect_timeout=5,
            options='-c statement_timeout=5000 -c lock_timeout=2000') as conn:
        with conn.cursor() as cur:
            for row in rows:
                cur.execute("""INSERT INTO nexus_meta_sandbox_events
                    (clinic_id,event_key,kind,delivery_state,sender_digest,
                     fingerprint,event_timestamp,provider_id_digest,received_at)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)
                    ON CONFLICT (clinic_id,event_key) DO NOTHING""", (*row, now))
                if cur.rowcount == 1:
                    inserted += 1
                else:
                    cur.execute("""SELECT fingerprint,provider_id_digest
                        FROM nexus_meta_sandbox_events WHERE clinic_id=%s AND event_key=%s""",
                        (row[0], row[1]))
                    found = cur.fetchone()
                    if (not found or len(found) != 2 or type(found[0]) is not str or
                            not hmac.compare_digest(found[0], row[5]) or
                            (found[1] is not None and found[1] != row[7])):
                        raise ValueError('Correlated provider identity collision')
                    if found[1] is None and row[7] is not None:
                        legacy_uncorrelated += 1
                    duplicates += 1
    return {'stored': inserted, 'duplicates': duplicates,
        'legacy_uncorrelated': legacy_uncorrelated, 'technical_only': True,
        'ack_authorized': True, 'patient_content_stored': False, 'messages_sent': 0}


def ingest_test_message(raw: bytes, *, clinic_id: str, digest_key: bytes,
                        test_phone_number_id: str, allowed_test_sender: str,
                        dsn: str, correlate_receipts: bool = False) -> dict:
    """Only call AFTER verified signature/routing/gates. Correlation default OFF.

    Opt-in requires a separately approved migration first. Missing schema fails
    closed without DDL or ACK; no attempt/send/credential/family record changes.
    """
    if type(correlate_receipts) is not bool:
        raise ValueError('Explicit correlation flag required')
    if correlate_receipts:
        rows = _parse_test_events(raw, correlate_receipts=True, clinic_id=clinic_id,
            digest_key=digest_key, test_phone_number_id=test_phone_number_id,
            allowed_test_sender=allowed_test_sender)
        return _persist_correlated_test_events(dsn, rows)
    rows = parse_test_events(raw, clinic_id=clinic_id, digest_key=digest_key,
                             test_phone_number_id=test_phone_number_id,
                             allowed_test_sender=allowed_test_sender)
    return persist_test_events(dsn, rows)
