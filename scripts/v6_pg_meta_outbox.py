"""Dedicated V6 private PostgreSQL Meta single-attempt outbound ledger.

No Meta credentials, HTTP calls, patient numbers, text, media, provider IDs
or event bodies are persisted here; only HMAC digests and categorical states.
Run/offer row locking and unique offer/phase prevent duplicate button sends.
An ATTEMPTED row means a provider effect is UNKNOWN after a crash: it may
never be sent a second time without explicit privileged reconciliation.
"""
from contextlib import contextmanager, closing
from datetime import datetime, timedelta
import hmac
import hashlib
import re

_RUN = re.compile(r"nia-v6-[a-z0-9][a-z0-9-]{4,80}\Z")
_REF = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}\Z")
_DIGEST = re.compile(r"[0-9a-f]{64}\Z")
_PROVIDER = re.compile(r"wamid\.[A-Za-z0-9._:+/=-]{1,490}\Z")


class V6MetaOutboxUnavailable(PermissionError):
    """Fails without exposing tenant/recipient or SQL details."""


class V6PgMetaOutbox:
    def __init__(self, connect, *, run_id, clinic_id, sender_digest,
                 digest_key, private_send_authority, enabled=False):
        if (not callable(connect)
                or type(run_id) is not str or not _RUN.fullmatch(run_id)
                or type(clinic_id) is not str or not _REF.fullmatch(clinic_id)
                or type(sender_digest) is not str
                or not _DIGEST.fullmatch(sender_digest)
                or type(digest_key) is not bytes or len(digest_key) < 32
                or not callable(private_send_authority)
                or type(enabled) is not bool):
            raise V6MetaOutboxUnavailable("Private Meta outbox unavailable")
        self._connect = connect
        self._binding = (run_id, clinic_id, sender_digest)
        self._key = digest_key
        self._authority = private_send_authority
        self._enabled = enabled

    @contextmanager
    def _tx(self):
        conn = self._connect()
        if getattr(conn, "autocommit", None) is not False:
            try:
                conn.close()
            finally:
                raise V6MetaOutboxUnavailable("Transactional database required")
        with closing(conn):
            with conn:
                with closing(conn.cursor()) as cur:
                    yield cur

    def _run_and_offer(self, cur, *, offer_ref, kind):
        run, clinic, sender = self._binding
        cur.execute("""SELECT opens_at,closes_at,authority_until,
                          fence_state,relay_enabled,consent_current,
                          calendar_exclusive,CLOCK_TIMESTAMP()
                       FROM nexus_v6_test.locked_run_state(%s)
                       WHERE clinic_id=%s""", (run, clinic))
        row = cur.fetchone()
        if not row:
            return False
        opens, closes, authority, state, relay, consent, exclusive, now = row
        if (any(type(t) is not datetime or t.tzinfo is None
                or t.utcoffset() is None for t in (
                    opens, closes, authority, now))
                or not opens <= now < closes <= authority
                or closes-opens > timedelta(hours=1)
                or authority-closes > timedelta(hours=2)
                or now+timedelta(seconds=30) >= closes
                or state != "RUNNING" or relay is not True
                or consent is not True or exclusive is not True):
            return False
        cur.execute("""SELECT state,expires_at,selected_slot,
                          selection_event_digest,confirmation_event_digest
                       FROM nexus_v6_test.offers
                       WHERE run_id=%s AND clinic_id=%s
                         AND sender_digest=%s AND offer_ref=%s
                       FOR SHARE""", (run, clinic, sender, offer_ref))
        offer = cur.fetchone()
        if (not offer or type(offer[1]) is not datetime
                or offer[1].tzinfo is None
                or (kind != "RECEIPT"
                    and offer[1]-now <= timedelta(seconds=30))):
            return False
        if kind == "SLOT":
            return offer[0] == "OFFERED" and offer[2] is None
        if kind == "RECEIPT":
            if (offer[0] != "CONFIRMED" or type(offer[2]) is not str
                    or type(offer[3]) is not str or type(offer[4]) is not str
                    or not _DIGEST.fullmatch(offer[3])
                    or not _DIGEST.fullmatch(offer[4])
                    or offer[3] == offer[4]):
                return False
            identity = "\0".join((run, clinic, sender, offer_ref, offer[2]))
            operation = "v6-" + hashlib.sha256(identity.encode()).hexdigest()
            # Same operation, same calendar, durable independently verified
            # Google receipt. Selection or POST alone never permits this phase.
            cur.execute("""SELECT b.event_id FROM nexus_v6_test.bookings b
                JOIN nexus_v6_test.runs r ON r.run_id=b.run_id
                WHERE b.run_id=%s AND b.clinic_id=%s AND r.clinic_id=%s
                  AND b.calendar_id=r.calendar_id AND b.operation_ref=%s
                  AND b.slot_id=%s AND b.state='CONFIRMED'
                  AND b.event_id IS NOT NULL FOR SHARE OF b""",
                (run, clinic, clinic, operation, offer[2]))
            receipt = cur.fetchone()
            return bool(receipt and type(receipt[0]) is str and receipt[0])
        return (kind == "CONFIRM" and offer[0] == "SELECTED"
                and type(offer[2]) is str
                and type(offer[3]) is str
                and _DIGEST.fullmatch(offer[3]) is not None)

    def receipt_available(self, offer_ref):
        with self._tx() as cur:
            return self._run_and_offer(cur, offer_ref=offer_ref, kind='RECEIPT')

    def claim_once(self, *, offer_ref, message_ref, menu_kind,
                   payload_digest):
        """One durable commit BEFORE any Meta HTTP request."""
        if (self._enabled is not True or type(offer_ref) is not str
                or not _REF.fullmatch(offer_ref)
                or type(message_ref) is not str or not _REF.fullmatch(message_ref)
                or menu_kind not in ("SLOT", "CONFIRM", "RECEIPT")
                or type(payload_digest) is not str
                or not _DIGEST.fullmatch(payload_digest)):
            return "DENIED"
        try:
            if self._authority(self._binding, offer_ref, menu_kind) is not True:
                return "DENIED"
            with self._tx() as cur:
                if (not self._run_and_offer(
                        cur, offer_ref=offer_ref, kind=menu_kind)
                        or self._authority(
                            self._binding, offer_ref, menu_kind) is not True):
                    return "DENIED"
                cur.execute("""INSERT INTO nexus_v6_test.outbound_attempts
                    (run_id,clinic_id,sender_digest,offer_ref,
                     message_ref,menu_kind,payload_digest,state)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,'ATTEMPTED')
                    ON CONFLICT DO NOTHING RETURNING message_ref""",
                    (*self._binding, offer_ref, message_ref,
                     menu_kind, payload_digest))
                if cur.fetchone() is not None:
                    return "CLAIMED"
                # Even a different request ID for this same offer + stage
                # cannot authorize another Meta POST.
                cur.execute("""SELECT clinic_id,sender_digest,message_ref,
                          payload_digest,state
                       FROM nexus_v6_test.outbound_attempts
                       WHERE run_id=%s AND offer_ref=%s AND menu_kind=%s
                       FOR UPDATE""", (
                           self._binding[0], offer_ref, menu_kind))
                old = cur.fetchone()
                if (old and old[:4] == (
                        self._binding[1], self._binding[2],
                        message_ref, payload_digest)):
                    return "ALREADY_ATTEMPTED"
                return "CONFLICT"
        except Exception:
            return "DENIED"

    def permit_post(self, *, offer_ref, message_ref, menu_kind,
                    payload_digest):
        """Fresh database/offer/sender approval AFTER claim, BEFORE Meta POST."""
        if (self._enabled is not True
                or type(offer_ref) is not str or not _REF.fullmatch(offer_ref)
                or type(message_ref) is not str or not _REF.fullmatch(message_ref)
                or menu_kind not in ("SLOT", "CONFIRM", "RECEIPT")
                or type(payload_digest) is not str
                or not _DIGEST.fullmatch(payload_digest)):
            return False
        try:
            if self._authority(
                    self._binding, offer_ref, menu_kind) is not True:
                return False
            with self._tx() as cur:
                if (not self._run_and_offer(
                        cur, offer_ref=offer_ref, kind=menu_kind)
                        or self._authority(
                            self._binding, offer_ref, menu_kind) is not True):
                    return False
                cur.execute("""SELECT 1 FROM
                    nexus_v6_test.outbound_attempts
                    WHERE run_id=%s AND clinic_id=%s
                      AND sender_digest=%s AND offer_ref=%s
                      AND message_ref=%s AND menu_kind=%s
                      AND payload_digest=%s AND state='ATTEMPTED'
                    LIMIT 1""", (
                        *self._binding, offer_ref, message_ref,
                        menu_kind, payload_digest))
                return cur.fetchone() is not None
        except Exception:
            return False

    def send_under_fence_once(self, *, offer_ref, message_ref,
                              menu_kind, payload_digest, operator_authority,
                              send):
        """Perform ONE bounded Meta call while the run's row lock is held.

        The ATTEMPTED claim must have been committed in claim_once first.
        This prevents a concurrent DB STOP/consent revocation from committing
        between the last DB permission check and Meta's HTTP POST. The lock
        lasts at most the transport's bounded timeout; never use an unbounded
        network sender here. If send throws or the commit is uncertain, the
        caller must record UNKNOWN and MUST NOT retry.
        """
        if (self._enabled is not True
                or type(offer_ref) is not str or not _REF.fullmatch(offer_ref)
                or type(message_ref) is not str or not _REF.fullmatch(message_ref)
                or menu_kind not in ("SLOT", "CONFIRM", "RECEIPT")
                or type(payload_digest) is not str or not _DIGEST.fullmatch(payload_digest)
                or not callable(operator_authority) or not callable(send)):
            return None
        try:
            if self._authority(self._binding, offer_ref, menu_kind) is not True:
                return None
            with self._tx() as cur:
                # locked_run_state obtains FOR SHARE on the actual run row.
                # DB revocation/STOP (UPDATE) cannot commit until this
                # transaction has released that row lock after the POST.
                if (not self._run_and_offer(
                        cur, offer_ref=offer_ref, kind=menu_kind)
                        or self._authority(
                            self._binding, offer_ref, menu_kind) is not True
                        or operator_authority() is not True):
                    return None
                cur.execute("""SELECT 1 FROM nexus_v6_test.outbound_attempts
                    WHERE run_id=%s AND clinic_id=%s AND sender_digest=%s
                      AND offer_ref=%s AND message_ref=%s
                      AND menu_kind=%s AND payload_digest=%s
                      AND state='ATTEMPTED' FOR UPDATE""",
                    (*self._binding, offer_ref, message_ref,
                     menu_kind, payload_digest))
                if cur.fetchone() is None:
                    return None
                return send()
        except Exception:
            # Unknown if transport was entered. Caller uses its local
            # attempt flag; a durable ATTEMPTED row remains non-retryable.
            return None

    def complete_once(self, *, message_ref, outcome,
                      provider_message_id=None):
        """Record a single HTTP result; never treat unknown as retryable.

        May run after run expiry/revocation, because it records a past
        provider effect instead of authorizing a new one.
        """
        if (self._enabled is not True
                or type(message_ref) is not str
                or not _REF.fullmatch(message_ref)
                or outcome not in ("ACCEPTED", "REJECTED", "UNKNOWN")
                or (outcome == "ACCEPTED" and (
                    type(provider_message_id) is not str
                    or _PROVIDER.fullmatch(provider_message_id) is None))
                or (outcome != "ACCEPTED"
                    and provider_message_id is not None)):
            return "DENIED"
        digest = (hmac.new(
            self._key, b"v6-meta-receipt\0"+
            provider_message_id.encode(), hashlib.sha256).hexdigest()
            if outcome == "ACCEPTED" else None)
        try:
            with self._tx() as cur:
                cur.execute("""UPDATE nexus_v6_test.outbound_attempts
                     SET state=%s,provider_digest=%s,
                         updated_at=CLOCK_TIMESTAMP()
                     WHERE run_id=%s AND clinic_id=%s
                       AND sender_digest=%s AND message_ref=%s
                       AND state='ATTEMPTED'
                     RETURNING message_ref""",
                    (outcome, digest, *self._binding, message_ref))
                if cur.fetchone() is not None:
                    return "RECORDED"
                cur.execute("""SELECT state,provider_digest FROM
                     nexus_v6_test.outbound_attempts
                     WHERE run_id=%s AND clinic_id=%s
                       AND sender_digest=%s AND message_ref=%s""",
                    (*self._binding, message_ref))
                old = cur.fetchone()
                return ("ALREADY_RECORDED" if old == (outcome, digest)
                        else "DENIED")
        except Exception:
            return "DENIED"

    def state(self, *, message_ref):
        """Sanitized, read-only result: never print provider ID or phone."""
        if type(message_ref) is not str or not _REF.fullmatch(message_ref):
            return None
        try:
            with self._tx() as cur:
                cur.execute("""SELECT state FROM
                    nexus_v6_test.outbound_attempts
                    WHERE run_id=%s AND clinic_id=%s
                      AND sender_digest=%s AND message_ref=%s""",
                    (*self._binding, message_ref))
                row = cur.fetchone()
                return row[0] if row is not None else None
        except Exception:
            return None

