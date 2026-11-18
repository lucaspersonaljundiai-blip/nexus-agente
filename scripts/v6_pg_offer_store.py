"""Durable two-click selection state for the isolated NEXUS V6 pilot.

Only the trusted private host supplies a transactional PostgreSQL connection.
No DDL, network calls, credentials, webhook ACK or Google WRITE are performed.
Selections and confirmations are persisted in separate, locked transactions;
both require the current V6 run and an unexpired matching offer.
"""
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
import json
import re

from .v6_existing_whatsapp_choice_bridge import V6SelectedSlot
from .v6_whatsapp_confirmation import V6SecondClick
from .v6_reused_menus import V6Offer, _valid
from .v8_solo_medical_approval import is_v8_run

_REF = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}\Z")
_RUN = re.compile(r"nia-v6-[a-z0-9][a-z0-9-]{4,80}\Z")
_DIGEST = re.compile(r"[0-9a-f]{64}\Z")


class V6OfferStoreUnavailable(PermissionError):
    """Sanitized refusal; never return PostgreSQL details to WhatsApp."""


@dataclass(frozen=True)
class StoredOffer:
    offer: V6Offer
    state: str
    selected_slot: str | None
    selection_event_digest: str | None
    confirmation_event_digest: str | None = None
    review_index: int = 0

    @property
    def review_audio_revision(self):
        return 200000 + 2*self.review_index

    @property
    def review_text_revision(self):
        return self.review_audio_revision + 1


class V6PgOfferStore:
    def __init__(self, connect, *, run_id, clinic_id, sender_digest):
        if (not callable(connect) or type(run_id) is not str
                or not _RUN.fullmatch(run_id)
                or type(clinic_id) is not str or not _REF.fullmatch(clinic_id)
                or type(sender_digest) is not str
                or not _DIGEST.fullmatch(sender_digest)):
            raise V6OfferStoreUnavailable("Trusted V6 offer store required")
        self._connect = connect
        self._binding = (run_id, clinic_id, sender_digest)
        self._v8 = is_v8_run(run_id)

    @contextmanager
    def _tx(self):
        conn = self._connect()
        if getattr(conn, "autocommit", None) is not False:
            try:
                conn.close()
            finally:
                raise V6OfferStoreUnavailable("Transactional connection required")
        with closing(conn):
            with conn:
                with closing(conn.cursor()) as cur:
                    yield cur

    def _run_allowed(self, cur):
        # Serialize with expiry, revocation and other V6 run transitions.
        cur.execute("""SELECT opens_at, closes_at, authority_until,
                    fence_state, relay_enabled, consent_current,
                    calendar_exclusive, CLOCK_TIMESTAMP()
                    FROM nexus_v6_test.locked_run_state(%s)
                    WHERE clinic_id=%s""",
                    self._binding[:2])
        row = cur.fetchone()
        if row is None:
            return None
        opens, closes, authority, state, relay, consent, exclusive, now = row
        if (any(type(t) is not datetime or t.tzinfo is None
                for t in (opens, closes, authority, now))
                or not opens <= now < closes <= authority
                or closes - opens > timedelta(hours=1)
                or authority - closes > timedelta(hours=2)
                or state != "RUNNING" or relay is not True
                or consent is not True or exclusive is not True):
            return None
        return now

    def _offer(self, cur, offer_ref, now, *, receipt_only=False):
        history_column = ', v8_previous_selections' if self._v8 else ''
        cur.execute(f"""SELECT expires_at, options_json, state,
                    selected_slot, selection_event_digest, confirmation_event_digest{history_column}
                    FROM nexus_v6_test.offers
                    WHERE run_id=%s AND clinic_id=%s
                      AND sender_digest=%s AND offer_ref=%s FOR UPDATE""",
                    (*self._binding, offer_ref))
        row = cur.fetchone()
        if row is None:
            return None
        expires, options, state, selected, selection_digest, confirmation_digest = row[:6]
        if (type(expires) is not datetime or expires.tzinfo is None
                or (not now < expires and not (
                    receipt_only is True and state == "CONFIRMED"))
                or type(options) is not list
                or not 1 <= len(options) <= 8):
            return None
        try:
            pairs = tuple((x[0], x[1]) for x in options)
            if any(type(x) is not list or len(x) != 2
                   or type(x[0]) is not str or type(x[1]) is not str
                   for x in options) or len(set(x[0] for x in pairs)) != len(pairs):
                return None
            offer = V6Offer(*self._binding, offer_ref, expires, pairs)
        except Exception:
            return None
        return (offer, state, selected, selection_digest, confirmation_digest, row[6] if self._v8 else ())

    @staticmethod
    def _snapshot(row):
        return StoredOffer(*row[:5], review_index=len(row[5]))

    def current(self, offer_ref):
        """Read only an active bound offer, never a grant to write Calendar."""
        if type(offer_ref) is not str or not _REF.fullmatch(offer_ref):
            return None
        try:
            with self._tx() as cur:
                now = self._run_allowed(cur)
                if now is None:
                    return None
                row = self._offer(cur, offer_ref, now)
                if row is None:
                    return None
                return self._snapshot(row)
        except Exception:
            return None

    def confirmed_for_receipt(self, offer_ref):
        """Read a past confirmed offer for notification only; never Calendar.

        The run and consent must still be valid. This does not extend the
        offer or let selection/confirmation/booking use an expired offer.
        """
        if type(offer_ref) is not str or not _REF.fullmatch(offer_ref):
            return None
        try:
            with self._tx() as cur:
                now = self._run_allowed(cur)
                if now is None:
                    return None
                row = self._offer(cur, offer_ref, now, receipt_only=True)
                if row is None or row[1] != "CONFIRMED":
                    return None
                return self._snapshot(row)
        except Exception:
            return None

    def issue_once(self, offer, *, digest_key, fresh_availability_approval):
        """Persist one approved offer before any WhatsApp menu is sent.

        The injected private authority must have independently verified a
        *fresh* scoped Google occupancy read, practitioner and operator
        approval; it must not be a caller-controlled HTTP boolean. This
        method cannot query Google, send a message or create a booking.
        """
        if not callable(fresh_availability_approval):
            return "DENIED"
        try:
            _valid(offer, digest_key)
            if (offer.run_id, offer.clinic_id, offer.sender_digest) != self._binding:
                return "DENIED"
            # Every offered start must be canonical, timezone-aware, future
            # and bounded. Reject loose visual labels at this durable layer.
            stamps = []
            for slot, label in offer.options:
                if len(label) > 40:
                    return "DENIED"
                stamp = datetime.fromisoformat(label)
                if (stamp.tzinfo is None or stamp.utcoffset() is None
                        or stamp.isoformat() != label):
                    return "DENIED"
                stamps.append(stamp)
            if fresh_availability_approval(offer) is not True:
                return "DENIED"
            with self._tx() as cur:
                now = self._run_allowed(cur)
                if (now is None or not now < offer.expires_at
                        or offer.expires_at > now + timedelta(minutes=10)
                        or any(t <= now or t > now + timedelta(days=46)
                               for t in stamps)):
                    return "DENIED"
                # This callback must be a local/revocable approval snapshot.
                # Never perform Google network I/O under a PostgreSQL lock.
                if fresh_availability_approval(offer) is not True:
                    return "DENIED"
                cur.execute("""INSERT INTO nexus_v6_test.offers
                    (run_id,clinic_id,sender_digest,offer_ref,expires_at,options_json)
                    VALUES (%s,%s,%s,%s,%s,%s::jsonb)
                    ON CONFLICT DO NOTHING RETURNING offer_ref""",
                    (*self._binding, offer.offer_ref, offer.expires_at,
                     json.dumps(offer.options)))
                if cur.fetchone() is not None:
                    return "ISSUED"
                stored = self._offer(cur, offer.offer_ref, now)
                if (stored is not None and stored[1] == "OFFERED"
                        and stored[0] == offer):
                    return "OFFER_REPLAY"
                return "CONFLICT"
        except Exception:
            return "DENIED"

    def record_selection(self, click):
        """Persist first click before ACK; never confirm or book a slot."""
        if (type(click) is not V6SelectedSlot
                or (click.run_id, click.clinic_id, click.sender_digest)
                   != self._binding or click.requires_second_click is not True
                or type(click.offer_ref) is not str
                or not _REF.fullmatch(click.offer_ref)
                or type(click.event_digest) is not str
                or not _DIGEST.fullmatch(click.event_digest)):
            return "DENIED"
        try:
            with self._tx() as cur:
                now = self._run_allowed(cur)
                row = self._offer(cur, click.offer_ref, now) if now else None
                if row is None or click.slot_id not in (x[0] for x in row[0].options):
                    return "DENIED"
                _, state, slot, selection_digest, _, previous = row
                # Meta may redeliver the original first-click webhook even
                # after the second click has been committed. Treat the exact
                # same signed event as an idempotent replay in both states.
                if state in ("SELECTED", "CONFIRMED") and (slot, selection_digest) == (
                        click.slot_id, click.event_digest):
                    return "SELECTION_REPLAY"
                if self._v8 and click.event_digest in previous:
                    return 'SELECTION_REPLAY'
                if self._v8 and state == 'SELECTED':
                    cur.execute("""UPDATE nexus_v6_test.offers
                        SET selected_slot=%s, selection_event_digest=%s,
                            v8_previous_selections=array_append(v8_previous_selections, selection_event_digest)
                        WHERE run_id=%s AND clinic_id=%s AND sender_digest=%s
                          AND offer_ref=%s AND state='SELECTED'""",
                        (click.slot_id, click.event_digest, *self._binding, click.offer_ref))
                    return 'SELECTED' if cur.rowcount == 1 else 'DENIED'
                if state != "OFFERED":
                    return "DENIED"
                cur.execute("""UPDATE nexus_v6_test.offers
                    SET state='SELECTED', selected_slot=%s,
                        selection_event_digest=%s
                    WHERE run_id=%s AND clinic_id=%s AND sender_digest=%s
                      AND offer_ref=%s AND state='OFFERED'""",
                    (click.slot_id, click.event_digest, *self._binding,
                     click.offer_ref))
                return "SELECTED" if cur.rowcount == 1 else "DENIED"
        except Exception:
            return "DENIED"

    def record_confirmation(self, click):
        """Persist independently signed second click before ACK.

        This marks only WhatsApp patient intent, not provider approval or a
        Calendar booking. Existing confirmations cannot be overwritten.
        """
        if (type(click) is not V6SecondClick
                or (click.run_id, click.clinic_id, click.sender_digest)
                   != self._binding
                or type(click.offer_ref) is not str
                or not _REF.fullmatch(click.offer_ref)
                or type(click.selection_event_digest) is not str
                or not _DIGEST.fullmatch(click.selection_event_digest)
                or type(click.confirmation_event_digest) is not str
                or not _DIGEST.fullmatch(click.confirmation_event_digest)
                or click.selection_event_digest == click.confirmation_event_digest):
            return "DENIED"
        try:
            with self._tx() as cur:
                now = self._run_allowed(cur)
                row = self._offer(cur, click.offer_ref, now) if now else None
                if row is None:
                    return "DENIED"
                _, state, slot, selection_digest, confirmation_digest, _ = row
                if (slot, selection_digest) != (click.slot_id,
                                                click.selection_event_digest):
                    return "DENIED"
                if state == "CONFIRMED":
                    return ("CONFIRMATION_REPLAY" if
                            confirmation_digest == click.confirmation_event_digest
                            else "DENIED")
                if state != "SELECTED":
                    return "DENIED"
                if self._v8:
                    cur.execute("SELECT 1 FROM nexus_v7_test.outbox WHERE run_id=%s AND clinic_id=%s "
                                "AND sender_digest=%s AND revision=%s AND stage='slot_review' "
                                "AND kind='text' AND state='ACCEPTED'",
                                (*self._binding, self._snapshot(row).review_text_revision))
                    if cur.fetchone() is None:
                        return 'DENIED'
                cur.execute("""UPDATE nexus_v6_test.offers
                    SET state='CONFIRMED', confirmation_event_digest=%s
                    WHERE run_id=%s AND clinic_id=%s AND sender_digest=%s
                      AND offer_ref=%s AND state='SELECTED'
                      AND selected_slot=%s AND selection_event_digest=%s""",
                    (click.confirmation_event_digest, *self._binding,
                     click.offer_ref, click.slot_id,
                     click.selection_event_digest))
                return "CONFIRMED_CLICK" if cur.rowcount == 1 else "DENIED"
        except Exception:
            return "DENIED"

