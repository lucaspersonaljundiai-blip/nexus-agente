"""Private read-only Google receipt reconciliation for an expired V6 TEST run.

This path is deliberately separate from START and the live booking executor:
it CAN read a previously attempted Google event and persist a *verified*
receipt, but CANNOT issue POST, retry a CREATE, reopen relay, or create offers.
All SQL and remote operations require the trusted private host's injected
connections/grant and operator authorization. No HTTP endpoint is created.
"""
from contextlib import closing
from datetime import datetime
import re

from nexus_integrado.nexus_adaptacao.calendar_write_candidate import (
    CalendarWriteCandidate, WriteIntent,
)
from .v6_pg_offer_store import StoredOffer
from .v6_reused_menus import V6Offer
from .v6_private_confirmed_executor import (
    confirmed_request, V6ConfirmedPrivateExecutor,
)
from .v6_pg_ledger import V6PgStore

_RUN = re.compile(r"nia-v6-[a-z0-9][a-z0-9-]{4,80}\Z")
_REF = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}\Z")


class V6ExpiredReceiptReconciler:
    """Resolve an existing uncertain Calendar operation after run expiry."""

    def __init__(self, *, connect, ledger, candidate, intent_for_request,
                 offer_ref, operator_reconcile_authority, enabled=False):
        if (not callable(connect) or type(ledger) is not V6PgStore
                or type(candidate) is not CalendarWriteCandidate
                or not callable(intent_for_request)
                or type(offer_ref) is not str or not _REF.fullmatch(offer_ref)
                or not callable(operator_reconcile_authority)
                or type(enabled) is not bool):
            raise PermissionError("Private receipt reconciliation unavailable")
        self._connect = connect
        self._ledger = ledger
        self._candidate = candidate
        self._resolve = intent_for_request
        self._offer_ref = offer_ref
        self._authority = operator_reconcile_authority
        self._enabled = enabled

    def _held_receipt(self):
        """Read one historical, confirmed two-click proof without reopening it.

        This deliberately does NOT use V6PgOfferStore.current(): after expiry,
        active-offer admission must fail while historical proof remains readable.
        """
        run_id, clinic_id, calendar_id = self._ledger._binding
        with closing(self._connect()) as conn:
            if getattr(conn, "autocommit", None) is not False:
                return None
            with conn:
                with closing(conn.cursor()) as cur:
                    cur.execute("""SELECT r.fence_state,r.relay_enabled,
                                  o.sender_digest,o.expires_at,o.options_json,
                                  o.state,o.selected_slot,
                                  o.selection_event_digest,
                                  o.confirmation_event_digest
                           FROM nexus_v6_test.runs r
                           JOIN nexus_v6_test.offers o
                             ON o.run_id=r.run_id AND o.clinic_id=r.clinic_id
                           WHERE r.run_id=%s AND r.clinic_id=%s
                             AND r.calendar_id=%s AND o.offer_ref=%s""",
                            (run_id, clinic_id, calendar_id, self._offer_ref))
                    row = cur.fetchone()
                    if not row or row[0:2] != ("HOLD", False):
                        return None
                    cur.execute("""SELECT 1 FROM nexus_v6_test.leases
                        WHERE run_id=%s AND state='ACTIVE' LIMIT 1""",
                        (run_id,))
                    if cur.fetchone() is not None:
                        return None
                    (_, _, sender_digest, expiry, options, state, selected,
                     selection_digest, confirmation_digest) = row
                    if (type(expiry) is not datetime or expiry.tzinfo is None
                            or not isinstance(options, list)
                            or not 1 <= len(options) <= 8
                            or any(not isinstance(x, list) or len(x) != 2
                                   or any(type(y) is not str for y in x)
                                   for x in options)):
                        return None
                    offer = V6Offer(run_id, clinic_id, sender_digest,
                                    self._offer_ref, expiry,
                                    tuple((x[0], x[1]) for x in options))
                    snapshot = StoredOffer(offer, state, selected,
                                           selection_digest, confirmation_digest)
                    req = confirmed_request(snapshot)
                    if req is None:
                        return None
                    cur.execute("""SELECT slot_id,state,event_id,
                                  write_attempted_at
                           FROM nexus_v6_test.bookings
                           WHERE run_id=%s AND clinic_id=%s
                             AND calendar_id=%s AND operation_ref=%s""",
                        (run_id, clinic_id, calendar_id, req.operation_ref))
                    receipt = cur.fetchone()
                    if (not receipt or receipt[0] != req.slot_id
                            or receipt[1] not in (
                                "WRITE_ATTEMPTED", "PENDING_RECONCILIATION",
                                "CONFIRMED")):
                        return None
                    if (receipt[1] != "CONFIRMED"
                            and (receipt[3] is None or receipt[2])):
                        return None
                    return req, snapshot, receipt[1], receipt[2]

    def reconcile_once(self):
        """Verify deterministic Google event by GET; never retry provider POST."""
        if self._enabled is not True:
            return "DENIED"
        try:
            before = self._held_receipt()
            if before is None:
                return "DENIED"
            req, snapshot, state, event_id = before
            if self._authority(req, snapshot) is not True:
                return "DENIED"
            intent = self._resolve(req)
            if (type(intent) is not WriteIntent
                    or intent.operation != "create"
                    or intent.expected_etag is not None
                    or (intent.clinic_id, intent.calendar_id,
                        intent.operation_id, intent.booking_id) != (
                        req.clinic_id, self._ledger._binding[2],
                        req.operation_ref, req.run_id + ":" + req.operation_ref)
                    or not V6ConfirmedPrivateExecutor._selected_time_matches(
                        snapshot, intent)):
                return "DENIED"
            self._candidate._validate(intent)
            result = self._candidate.reconcile(intent)
            if (result.state != "applied"
                    or result.event_id != intent.event_id):
                return "PENDING_RECONCILIATION"
            # Authorization/ownership may change during remote GET. Repeat
            # the DB read and intent proof before writing any receipt.
            after = self._held_receipt()
            if (after is None or after[0] != req or after[1] != snapshot
                    or self._authority(req, snapshot) is not True
                    or self._resolve(req) != intent):
                return "DENIED"
            if after[2] == "CONFIRMED":
                return ("VERIFIED" if after[3] == intent.event_id
                        else "PENDING_RECONCILIATION")
            if self._ledger.confirm_once(req, intent.event_id) is True:
                return "VERIFIED"
            return "PENDING_RECONCILIATION"
        except Exception:
            # A 404, timeout, unknown credential or SQL error is never
            # permission to retry provider WRITE or mark booking complete.
            return "PENDING_RECONCILIATION"
