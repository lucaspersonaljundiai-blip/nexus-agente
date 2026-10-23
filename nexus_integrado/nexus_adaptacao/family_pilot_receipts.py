"""Durable correlation ledger for the isolated family-pilot runtime.

This ledger does not send, connect, commit, bootstrap on import, or alter the
pilot's delivery_state. Callers must supply a transactional DB cursor, roll
back on EVERY exception, and commit before acknowledging a receipt. Schema installation is an explicit administrative migration, never a runtime
side effect. Runtime verifies the ledger before sending or recording statuses. No real-patient or Calendar data is touched.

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
    """Explicit migration primitive; NEVER call implicitly on runtime import."""
    for statement in _SCHEMA:
        cur.execute(statement)


class ReceiptSchemaUnavailable(RuntimeError):
    """Generic fail-closed schema gate; caller must rollback, never send/retry."""


def install_pilot_runtime_schema(cur, *, confirmation: str) -> None:
    """EXPLICIT private admin migration, never called by request/report/sender.

    Caller owns transaction/authorization/rollback. No role grants or contacts,
    consent, booking window, messages or other application data are created.
    Prerequisite contact enrollment schema remains separately administered.
    """
    if confirmation != 'INSTALL_FICTIONAL_PILOT_RUNTIME_SCHEMA':
        raise PermissionError('Explicit administrative migration required')
    from .family_pilot_pg import _SESSION_SQL, _BOOKING_SQL, _EVENTS_SQL, _META_STATUS_SQL
    from .family_pilot_window import bootstrap
    for statement in (_SESSION_SQL,_BOOKING_SQL,_EVENTS_SQL,_META_STATUS_SQL):
        cur.execute(statement)
    bootstrap(cur)
    install_schema(cur)
    verify_schema(cur)


def verify_schema(cur) -> None:
    """Read-only PG16 ledger contract using the SAME unqualified runtime names.

    LIMIT 0 takes relation access-share locks for this transaction; inspection
    uses resolved OIDs, not an assumed public schema. No clinical rows are read.
    Never repairs schema or commits. Concurrent admin changes AFTER claim commit
    are outside this gate; a lost receipt association must still never resend.
    """
    try:
        cur.execute('SELECT clinic_id,provider_ref,event_digest FROM nexus_family_reply_refs LIMIT 0')
        cur.execute('SELECT clinic_id,provider_ref,provider_state FROM nexus_family_reply_receipts LIMIT 0')
        cur.execute("""SELECT c.relname,c.relkind,a.attname,
            pg_catalog.format_type(a.atttypid,a.atttypmod),a.attnotnull,a.attgenerated,a.attidentity
            FROM pg_catalog.pg_class c JOIN pg_catalog.pg_attribute a ON a.attrelid=c.oid
            WHERE c.oid IN (pg_catalog.to_regclass('nexus_family_reply_refs'),
                           pg_catalog.to_regclass('nexus_family_reply_receipts'))
              AND a.attnum>0 AND NOT a.attisdropped""")
        expected={(table,'r',column,'text',True,'','') for table,columns in (
            ('nexus_family_reply_refs',('clinic_id','provider_ref','event_digest')),
            ('nexus_family_reply_receipts',('clinic_id','provider_ref','provider_state')))
            for column in columns}
        rows=cur.fetchall()
        if len(rows)!=6 or set(rows)!=expected:raise ValueError()
        cur.execute("""SELECT c.relname,k.contype,
            ARRAY(SELECT a.attname FROM pg_catalog.unnest(k.conkey) WITH ORDINALITY v(num,ord)
                  JOIN pg_catalog.pg_attribute a ON a.attrelid=k.conrelid AND a.attnum=v.num ORDER BY v.ord),
            k.convalidated,k.condeferrable,k.condeferred,
            CASE WHEN k.contype IN ('p','u') THEN i.indisvalid AND i.indisready AND i.indisunique AND i.indpred IS NULL ELSE TRUE END,
            k.confrelid=pg_catalog.to_regclass('nexus_family_pilot_events'),
            ARRAY(SELECT a.attname FROM pg_catalog.unnest(k.confkey) WITH ORDINALITY v(num,ord)
                  JOIN pg_catalog.pg_attribute a ON a.attrelid=k.confrelid AND a.attnum=v.num ORDER BY v.ord),
            k.confupdtype,k.confdeltype,pg_catalog.pg_get_constraintdef(k.oid)
            FROM pg_catalog.pg_constraint k JOIN pg_catalog.pg_class c ON c.oid=k.conrelid
            LEFT JOIN pg_catalog.pg_index i ON i.indexrelid=k.conindid
            WHERE k.conrelid IN (pg_catalog.to_regclass('nexus_family_reply_refs'),
                                pg_catalog.to_regclass('nexus_family_reply_receipts'))""")
        required={('nexus_family_reply_refs','p',('clinic_id','provider_ref')),
                  ('nexus_family_reply_refs','u',('clinic_id','event_digest')),
                  ('nexus_family_reply_refs','f',('clinic_id','event_digest')),
                  ('nexus_family_reply_receipts','p',('clinic_id','provider_ref','provider_state')),
                  ('nexus_family_reply_receipts','c',('provider_state',))}
        found=set()
        for table,kind,columns,valid,deferrable,deferred,index_ok,events_fk,target,update,delete,definition in cur.fetchall():
            identity=(table,kind,tuple(columns))
            if identity not in required:raise ValueError()
            if valid is not True or deferrable is not False or deferred is not False or index_ok is not True:raise ValueError()
            if kind=='f' and (events_fk is not True or tuple(target)!=('clinic_id','event_digest')
                              or update!='a' or delete!='a'):raise ValueError()
            if kind=='c' and ''.join(definition.split()) != "CHECK((provider_state=ANY(ARRAY['sent'::text,'delivered'::text,'read'::text,'failed'::text])))":raise ValueError()
            if identity in found:raise ValueError()
            found.add(identity)
        if found!=required:raise ValueError()
    except Exception:
        raise ReceiptSchemaUnavailable('Pilot receipt schema unavailable; administrative migration required') from None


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

