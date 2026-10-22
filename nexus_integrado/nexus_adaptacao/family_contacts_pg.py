"""Owner-only WhatsApp contact enrollment for the FICTIONAL family pilot.

Accepted only after the Meta webhook signature and clinic routing have been
validated by meta_webhook_wsgi. No participant's phone is retained: a keyed
digest links their FUTURE incoming WhatsApp messages to their simulated role.
Commands come from the already-pinned test administrator. No outbound sends.
The administrative command includes a phone number in transit; never log
request bodies, original phone numbers or their hashes.

Syntax:
  NEXUS CADASTRAR PAI 5511999999999
  NEXUS CADASTRAR ESPOSA 5511999999999
  NEXUS CADASTRAR MAE 5511999999999
  NEXUS CADASTRAR IRMA 5511999999999
  NEXUS CADASTRAR MEDICO 5511999999999
  NEXUS PARTICIPANTES

Explicit recipient consent and Meta test-number recipient verification are
SEPARATE requirements; enrollment alone grants no automatic send permission.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import re

from .integration_envelope import _reject_duplicate_json_fields

_ROLES = frozenset(("PAI", "ESPOSA", "MAE", "IRMA", "MEDICO"))
_COMMAND = re.compile(r"NEXUS CADASTRAR (PAI|ESPOSA|MAE|IRMA|MEDICO) (55[0-9]{10,11})\Z")
_START = re.compile(r"NEXUS ABRIR ([0-9]{4}-[0-9]{2}-[0-9]{2}) ([0-9]{2}:[0-9]{2})\Z")
_E164_DIGITS = re.compile(r"[0-9]{10,15}\Z")
_MESSAGE_ID = re.compile(r"[A-Za-z0-9._:+/=-]{5,240}\Z")
_SCHEMA = """CREATE TABLE IF NOT EXISTS nexus_family_pilot_contacts (
    clinic_id TEXT NOT NULL,
    role TEXT NOT NULL,
    contact_digest TEXT NOT NULL,
    registered_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    consent_confirmed BOOLEAN NOT NULL DEFAULT FALSE,
    PRIMARY KEY(clinic_id, role),
    UNIQUE(clinic_id, contact_digest)
)"""
_RECEIPTS = """CREATE TABLE IF NOT EXISTS nexus_family_pilot_admin_events (
    clinic_id TEXT NOT NULL,
    message_digest TEXT NOT NULL,
    command_digest TEXT NOT NULL,
    recorded_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (clinic_id,message_digest)
)"""


class NotFamilyCommand(ValueError):
    """An ordinary sandbox event, not an administrative family command."""


def _digest(key: bytes, *parts: str) -> str:
    return hmac.new(key, "\0".join(parts).encode("utf-8"),
                    hashlib.sha256).hexdigest()


def _read_admin_message(raw: bytes, *, owner: str, phone_id: str) -> tuple[str, str]:
    """Read exactly one owner text command; do not return unapproved text."""
    if not isinstance(raw, bytes) or not 0 < len(raw) <= 256000:
        raise ValueError("Invalid signed body")
    payload = json.loads(raw, object_pairs_hook=_reject_duplicate_json_fields)
    if not isinstance(payload, dict):
        raise NotFamilyCommand()
    entries = payload.get("entry", [])
    if type(entries) is not list or len(entries) != 1:
        raise NotFamilyCommand()
    changes = entries[0].get("changes", [])
    if type(changes) is not list or len(changes) != 1:
        raise NotFamilyCommand()
    value = changes[0].get("value", {})
    if type(value) is not dict or value.get("metadata", {}).get("phone_number_id") != phone_id:
        raise PermissionError("Wrong test phone")
    messages = value.get("messages", [])
    if type(messages) is not list or len(messages) != 1 or value.get("statuses"):
        raise NotFamilyCommand()
    event = messages[0]
    if type(event) is not dict or event.get("type") != "text":
        raise NotFamilyCommand()
    body = event.get("text", {}).get("body")
    if type(body) is not str or not (
            body.startswith("NEXUS CADASTRAR ") or
            body.startswith("NEXUS ABRIR ") or
            body in ("NEXUS PARTICIPANTES", "NEXUS RELATORIO")):
        raise NotFamilyCommand()
    sender = event.get("from")
    if not isinstance(sender, str) or not hmac.compare_digest(sender, owner):
        raise PermissionError("Only the designated operator may enroll participants")
    wamid = event.get("id")
    if not isinstance(wamid, str) or not _MESSAGE_ID.fullmatch(wamid):
        raise ValueError("Invalid event ID")
    return body, wamid


def parse_owner_command(raw: bytes, *, owner: str, phone_id: str,
                        digest_key: bytes, clinic_id: str) -> dict:
    """Return opaque registration intent, never raw contacts."""
    if (not isinstance(digest_key, bytes) or len(digest_key) < 32
            or not isinstance(clinic_id, str) or not clinic_id):
        raise ValueError("Sandbox configuration missing")
    if not isinstance(owner, str) or not _E164_DIGITS.fullmatch(owner):
        raise ValueError("Owner not configured")
    if phone_id != "1368227223044885":
        raise PermissionError("Only the pinned Meta test number")
    body, wamid = _read_admin_message(raw, owner=owner, phone_id=phone_id)
    event_digest = _digest(digest_key, "family_admin_message", clinic_id, wamid)
    cmd_digest = _digest(digest_key, "family_admin_command", clinic_id, body)
    if body == "NEXUS PARTICIPANTES":
        return {"action": "status", "role": None, "contact_digest": None,
                "event_digest": event_digest, "command_digest": cmd_digest}
    if body == "NEXUS RELATORIO":
        return {"action": "report", "role": None, "contact_digest": None,
                "event_digest": event_digest, "command_digest": cmd_digest}
    opening = _START.fullmatch(body)
    if opening:
        from .family_pilot_window import parse_local_start
        starts = parse_local_start(opening.group(1),opening.group(2))
        return {"action":"schedule","role":None,"contact_digest":None,
                "event_digest":event_digest,"command_digest":cmd_digest,
                "opens_at":starts}
    match = _COMMAND.fullmatch(body)
    if not match:
        raise ValueError("Invalid family enrollment command")
    role, contact = match.groups()
    if role not in _ROLES or not _E164_DIGITS.fullmatch(contact):
        raise ValueError("Invalid test role or contact")
    if hmac.compare_digest(contact, owner):
        raise PermissionError("Owner is not one of the five test recipients")
    return {"action": "register", "role": role,
            "contact_digest": _digest(digest_key, "family_contact", clinic_id, contact),
            "event_digest": event_digest, "command_digest": cmd_digest}


def persist_owner_command(dsn: str, *, clinic_id: str, command: dict) -> dict:
    """Idempotent registration: no phone stored and no outbound network request.

    Each message ID must have the same command digest on replay. Database
    uniqueness forbids one family number from receiving two clinical roles.
    """
    if not isinstance(dsn, str) or not dsn.startswith(("postgresql://","postgres://")):
        raise ValueError("Database not configured")
    if command["action"] not in ("register", "status","schedule","report"):
        raise ValueError("Invalid action")
    import psycopg

    with psycopg.connect(dsn, connect_timeout=5) as conn:
        with conn.cursor() as cur:
            cur.execute(_SCHEMA)
            cur.execute(_RECEIPTS)
            cur.execute("""SELECT command_digest FROM nexus_family_pilot_admin_events
                WHERE clinic_id=%s AND message_digest=%s""",
                        (clinic_id, command["event_digest"]))
            row = cur.fetchone()
            if row:
                if not hmac.compare_digest(row[0], command["command_digest"]):
                    raise ValueError("Message ID collision")
                return {"accepted": True, "duplicate": True,
                        "action": command["action"], "role": command["role"]}
            if command["action"] == "schedule":
                from .family_pilot_window import configure
                window = configure(cur,clinic_id,starts_at=command["opens_at"])
            elif command["action"] == "report":
                from .family_pilot_report import prepare_family_report
                report = prepare_family_report(cur,clinic_id)
            if command["action"] == "register":
                # A role change invalidates its old consent; the new number
                # must opt-in explicitly when testing begins.
                cur.execute("""INSERT INTO nexus_family_pilot_contacts
                    (clinic_id,role,contact_digest,consent_confirmed)
                    VALUES (%s,%s,%s,FALSE)
                    ON CONFLICT (clinic_id,role) DO UPDATE
                    SET contact_digest=EXCLUDED.contact_digest,
                        consent_confirmed=FALSE,registered_at=NOW()""",
                    (clinic_id, command["role"], command["contact_digest"]))
            cur.execute("""INSERT INTO nexus_family_pilot_admin_events
                (clinic_id,message_digest,command_digest) VALUES(%s,%s,%s)""",
                (clinic_id, command["event_digest"], command["command_digest"]))
            cur.execute("""SELECT role FROM nexus_family_pilot_contacts
                WHERE clinic_id=%s ORDER BY role""", (clinic_id,))
            roles = [row[0] for row in cur.fetchall()]
    result = {"accepted": True, "duplicate": False,
            "action": command["action"], "role": command["role"],
            "registered_roles": roles, "registered_count": len(roles),
            "messages_sent": 0, "real_booking_performed": False}
    if command["action"] == "schedule":
        result["window"] = window
    if command["action"] == "report":
        result["report"] = report
    return result


def ingest_owner_command(raw: bytes, *, clinic_id: str, digest_key: bytes,
                         test_phone_number_id: str, allowed_test_sender: str,
                         dsn: str) -> dict:
    """Call ONLY after authenticating raw Meta signature and clinic route."""
    intent = parse_owner_command(
        raw, owner=allowed_test_sender, phone_id=test_phone_number_id,
        digest_key=digest_key, clinic_id=clinic_id)
    return persist_owner_command(dsn, clinic_id=clinic_id, command=intent)
