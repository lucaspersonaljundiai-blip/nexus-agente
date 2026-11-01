"""Durable correlation ledger for the isolated family-pilot runtime.

This ledger does not send, connect, commit, bootstrap on import, or alter the
pilot's delivery_state. Callers must supply a transactional DB cursor, roll
back on EVERY exception, and commit before acknowledging a receipt. An explicit
operator migration installs the ledger tables before the runtime is enabled. No real-patient or Calendar data is touched.

A verified signed status and an accepted provider response must use the SAME
clinic, Meta test phone, contact digest, and digest key. Preserve the original
key for outstanding messages across key rotations; this module has no key
migration facility. Raw provider IDs are never persisted or returned.

Receipt observations are a SET, not a guessed latest status: timestamps cannot
prove ordering and 'failed' must not erase 'delivered'/'read'. No result permits
retrying an ambiguous send. A crash before saving the provider ID remains an
uncorrelated attempt, never a reason to send again.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import re

from .family_pilot_schema import schema_boundary

_TEST_PHONE = "1368227223044885"
_DIGEST = re.compile(r"[0-9a-f]{64}\Z")
_PROVIDER = re.compile(r"wamid\.[A-Za-z0-9._:+/=-]{1,234}\Z")
_STATES = ("sent", "delivered", "read", "failed")
_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS nexus_family_reply_refs (
        clinic_id TEXT NOT NULL,
        provider_ref TEXT NOT NULL,
        event_digest TEXT NOT NULL,
        PRIMARY KEY (clinic_id, provider_ref),
        UNIQUE (clinic_id, event_digest),
        FOREIGN KEY (clinic_id, event_digest)
          REFERENCES nexus_family_pilot_events (clinic_id, event_digest)
    )""",
    """CREATE TABLE IF NOT EXISTS nexus_family_reply_receipts (
        clinic_id TEXT NOT NULL,
        provider_ref TEXT NOT NULL,
        provider_state TEXT NOT NULL
          CHECK (provider_state IN ('sent','delivered','read','failed')),
        PRIMARY KEY (clinic_id, provider_ref, provider_state)
    )""",
)


def install_schema(cur) -> None:
    """Explicit migration primitive; NEVER call from the request/send path or on import."""
    for statement in _SCHEMA:
        cur.execute(statement)


@schema_boundary
def require_schema(cur, *, clinic_id) -> None:
    """Read-only pre-send check; no schema repair and no send permission.

    Run in the claim transaction before any external attempt. Selecting actual
    columns detects missing relations and legacy/incomplete ledger layouts.
    """
    cur.execute("""SELECT clinic_id,provider_ref,event_digest
        FROM nexus_family_reply_refs WHERE FALSE""")
    cur.execute("""SELECT clinic_id,provider_ref,provider_state
        FROM nexus_family_reply_receipts WHERE FALSE""")
    require_reply_privileges(cur, clinic_id=clinic_id)


@schema_boundary
def require_reply_privileges(cur, *, clinic_id) -> None:
    """Read-only effective privilege preflight, before send claim/HTTP.

    Covers the correlation write after HTTP so known missing privileges cannot
    create an avoidable external-effect/local-ACK split. It grants nothing and
    cannot guarantee against later revocation/network/commit uncertainty.
    """
    # Matches the separately reviewed clinic-pinned INSERT policy. Reject a
    # wrong/missing tenant BEFORE a claim or external HTTP attempt.
    if type(clinic_id) is not str or clinic_id!='nexus-piloto':
        raise PermissionError('Restricted reply clinic unavailable')
    cur.execute("""SELECT current_user='nexus_pilot_runtime_v1'
        AND has_schema_privilege(current_user,'public','USAGE')
        AND NOT EXISTS (
          SELECT 1 FROM (VALUES
            ('public.nexus_family_reply_refs','clinic_id','INSERT'),
            ('public.nexus_family_reply_refs','provider_ref','INSERT'),
            ('public.nexus_family_reply_refs','event_digest','INSERT'),
            ('public.nexus_family_reply_refs','clinic_id','SELECT'),
            ('public.nexus_family_reply_refs','provider_ref','SELECT'),
            ('public.nexus_family_reply_refs','event_digest','SELECT'),
            ('public.nexus_family_reply_receipts','clinic_id','INSERT'),
            ('public.nexus_family_reply_receipts','provider_ref','INSERT'),
            ('public.nexus_family_reply_receipts','provider_state','INSERT'),
            ('public.nexus_family_reply_receipts','clinic_id','SELECT'),
            ('public.nexus_family_reply_receipts','provider_ref','SELECT'),
            ('public.nexus_family_reply_receipts','provider_state','SELECT'),
            ('public.nexus_family_pilot_events','clinic_id','SELECT'),
            ('public.nexus_family_pilot_events','event_digest','SELECT'),
            ('public.nexus_family_pilot_events','sender_digest','SELECT'),
            ('public.nexus_family_pilot_events','reply_text','SELECT'),
            ('public.nexus_family_pilot_events','reply_payload','SELECT'),
            ('public.nexus_family_pilot_events','delivery_state','SELECT'),
            ('public.nexus_family_pilot_events','delivery_state','UPDATE'),
            ('public.nexus_family_pilot_contacts','clinic_id','SELECT'),
            ('public.nexus_family_pilot_contacts','contact_digest','SELECT'),
            ('public.nexus_family_pilot_contacts','consent_confirmed','SELECT'),
            ('public.nexus_family_pilot_contacts','role','SELECT')
          ) AS required(relation_name,column_name,privilege)
          WHERE NOT has_column_privilege(current_user,relation_name,column_name,privilege)
        )""")
    row=cur.fetchone()
    if type(row) is not tuple or len(row)!=1 or row[0] is not True:
        raise PermissionError('Restricted reply persistence privileges unavailable')


def _identity(*, clinic_id: str, phone_id: str, sender_digest: str,
              provider_id: str, digest_key: bytes) -> str:
    if (type(clinic_id) is not str or not 0 < len(clinic_id) <= 200 or
            type(phone_id) is not str or phone_id != _TEST_PHONE or
            type(sender_digest) is not str or not _DIGEST.fullmatch(sender_digest) or
            type(provider_id) is not str or not _PROVIDER.fullmatch(provider_id) or
            type(digest_key) is not bytes or len(digest_key) < 32):
        raise ValueError("Invalid receipt identity")
    # Length-safe encoding; clinic boundaries cannot collide via delimiters.
    body = json.dumps(["family_reply_ref_v1", clinic_id, phone_id,
                       sender_digest, provider_id], ensure_ascii=True,
                      separators=(",", ":")).encode("ascii")
    return hmac.new(digest_key, body, hashlib.sha256).hexdigest()


def _snapshot(cur, clinic_id: str, provider_ref: str) -> dict:
    cur.execute("""SELECT event_digest FROM nexus_family_reply_refs
        WHERE clinic_id=%s AND provider_ref=%s""", (clinic_id, provider_ref))
    binding = cur.fetchone()
    cur.execute("""SELECT provider_state FROM nexus_family_reply_receipts
        WHERE clinic_id=%s AND provider_ref=%s""", (clinic_id, provider_ref))
    observed = {row[0] for row in cur.fetchall()}
    correlated = binding is not None
    return {"correlated": correlated,
            "event_digest": binding[0] if correlated else None,
            "observed_states": [state for state in _STATES if state in observed],
            "delivery_confirmed": correlated and bool(observed & {"delivered", "read"}),
            "failure_observed": "failed" in observed,
            "retry_allowed": False}


@schema_boundary
def bind_accepted_reply(cur, *, event_digest: str, clinic_id: str,
                        phone_id: str, sender_digest: str, provider_id: str,
                        digest_key: bytes) -> dict:
    """Bind an accepted response, within caller's transaction, without sending.

    Caller must validate actual provider acceptance before calling. A duplicate
    identical association is harmless; conflicting associations fail closed.
    Existing reply/contact identity must match; queued/none cannot be bound.
    """
    ref = _identity(clinic_id=clinic_id, phone_id=phone_id,
                    sender_digest=sender_digest, provider_id=provider_id,
                    digest_key=digest_key)
    if type(event_digest) is not str or not _DIGEST.fullmatch(event_digest):
        raise ValueError("Invalid reply identity")
    cur.execute("""SELECT sender_digest, delivery_state FROM nexus_family_pilot_events
        WHERE clinic_id=%s AND event_digest=%s""", (clinic_id, event_digest))
    row = cur.fetchone()
    if not row or row[0] != sender_digest or row[1] not in ("attempted", "accepted", "unknown"):
        raise ValueError("No matching attempted reply")
    cur.execute("""INSERT INTO nexus_family_reply_refs
        (clinic_id, provider_ref, event_digest) VALUES (%s,%s,%s)
        ON CONFLICT DO NOTHING""", (clinic_id, ref, event_digest))
    cur.execute("""SELECT event_digest FROM nexus_family_reply_refs
        WHERE clinic_id=%s AND provider_ref=%s""", (clinic_id, ref))
    binding = cur.fetchone()
    if not binding or binding[0] != event_digest:
        raise ValueError("Conflicting reply association")
    return _snapshot(cur, clinic_id, ref)


@schema_boundary
def record_verified_receipt(cur, *, provider_state: str, clinic_id: str,
                            phone_id: str, sender_digest: str,
                            provider_id: str, digest_key: bytes) -> dict:
    """Store ONLY a previously signature/route-verified receipt.

    May precede the binding (webhook can outrun the send response). Unmatched
    evidence stays uncorrelated, cannot confirm delivery, and cannot resend.
    No participant re-consent is needed to retain historical delivery evidence;
    this primitive grants no permission to contact anyone.
    """
    ref = _identity(clinic_id=clinic_id, phone_id=phone_id,
                    sender_digest=sender_digest, provider_id=provider_id,
                    digest_key=digest_key)
    if type(provider_state) is not str or provider_state not in _STATES:
        raise ValueError("Invalid receipt state")
    cur.execute("""INSERT INTO nexus_family_reply_receipts
        (clinic_id, provider_ref, provider_state) VALUES (%s,%s,%s)
        ON CONFLICT DO NOTHING""", (clinic_id, ref, provider_state))
    return _snapshot(cur, clinic_id, ref)


@schema_boundary
def inspect_reply_receipts(cur, *, clinic_id: str, event_digest: str) -> dict:
    """Read durable correlation after restart without needing the raw wamid."""
    if (type(clinic_id) is not str or not 0 < len(clinic_id) <= 200 or
            type(event_digest) is not str or not _DIGEST.fullmatch(event_digest)):
        raise ValueError("Invalid reply identity")
    cur.execute("""SELECT provider_ref FROM nexus_family_reply_refs
        WHERE clinic_id=%s AND event_digest=%s""", (clinic_id, event_digest))
    row = cur.fetchone()
    if row is None:
        return {"correlated": False, "event_digest": None,
                "observed_states": [], "delivery_confirmed": False,
                "failure_observed": False, "retry_allowed": False}
    return _snapshot(cur, clinic_id, row[0])

