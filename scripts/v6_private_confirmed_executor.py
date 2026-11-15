"""TEST-only private executor joining durable WhatsApp confirmation to Calendar.

This is the *only* proposed V6 pilot entrypoint for provider WRITE. It never
loads credentials, starts a service, deploys, sends WhatsApp, or connects at
import. Trusted host injects a pre-existing isolated PostgreSQL connection,
an authorized test-calendar candidate and live professional/operator approval.
The public webhook must never call the low-level booking executor directly.
"""
import hashlib
import re

from nexus_integrado.nexus_adaptacao.calendar_write_candidate import (
    CalendarWriteCandidate,
)
from .v6_calendar_candidate_adapter import V6CalendarCandidateAdapter
from .v6_independent_booking import Request, Outcome, execute
from .v6_independent_gate import V6WriteGate
from .v6_pg_ledger import V6PgStore
from .v6_pg_offer_store import V6PgOfferStore, StoredOffer

_DIGEST = re.compile(r"[0-9a-f]{64}\Z")
_REF = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}\Z")


def confirmed_request(snapshot):
    """Derive one stable operation ID from the persisted second-click proof.

    A WhatsApp selection by itself, an arbitrary request ID, a stale offer or
    an incomplete proof cannot create a booking command.
    """
    if type(snapshot) is not StoredOffer:
        return None
    offer = snapshot.offer
    if (snapshot.state != "CONFIRMED"
            or snapshot.selected_slot not in (s for s, _ in offer.options)
            or type(snapshot.selection_event_digest) is not str
            or type(snapshot.confirmation_event_digest) is not str
            or not _DIGEST.fullmatch(snapshot.selection_event_digest)
            or not _DIGEST.fullmatch(snapshot.confirmation_event_digest)
            or snapshot.selection_event_digest == snapshot.confirmation_event_digest
            or type(offer.offer_ref) is not str
            or not _REF.fullmatch(offer.offer_ref)):
        return None
    identity = "\0".join((offer.run_id, offer.clinic_id, offer.sender_digest,
                         offer.offer_ref, snapshot.selected_slot))
    operation_ref = "v6-" + hashlib.sha256(identity.encode("utf-8")).hexdigest()
    return Request(offer.run_id, offer.clinic_id, operation_ref,
                   snapshot.selected_slot)


class V6ConfirmedPrivateExecutor:
    """Rechecks two-click proof, PostgreSQL run, operator grant before POST."""

    def __init__(self, *, offer_store, ledger, gate, candidate,
                 intent_for_request, professional_authority, offer_ref,
                 enabled=False):
        if (type(offer_store) is not V6PgOfferStore
                or type(ledger) is not V6PgStore
                or type(gate) is not V6WriteGate
                or type(candidate) is not CalendarWriteCandidate
                or not callable(intent_for_request)
                or not callable(professional_authority)
                or type(offer_ref) is not str or not _REF.fullmatch(offer_ref)
                or type(enabled) is not bool
                or offer_store._binding[:2] != ledger._binding[:2]
                or gate.run_id != ledger._binding[0]
                or gate.calendar_id != ledger._binding[2]):
            raise PermissionError("Trusted V6 private runtime required")
        self._offers = offer_store
        self._ledger = ledger
        self._gate = gate
        self._candidate = candidate
        self._resolve = intent_for_request
        self._approval = professional_authority
        self._offer_ref = offer_ref
        self._enabled = enabled

    def _matching_proof(self, req):
        if self._enabled is not True or type(req) is not Request:
            return None
        snapshot = self._offers.current(self._offer_ref)
        if snapshot is None:
            return None
        return snapshot if confirmed_request(snapshot) == req else None

    def authorize_under_lock(self, req):
        """Fresh database proof + independent professional/operator authority.

        Called before a booking claim, after prewrite commit, and again at
        Calendar's actual prewrite guard. A revoked grant always fails closed.
        """
        try:
            snapshot = self._matching_proof(req)
            return (snapshot is not None
                    and self._ledger.authorize_under_lock(req) is True
                    and self._approval(req, snapshot) is True)
        except Exception:
            return False

    def run_once(self):
        """Return outcome only; no patient notification or Meta ACK here."""
        try:
            if self._enabled is not True:
                return Outcome.DENIED
            snapshot = self._offers.current(self._offer_ref)
            req = confirmed_request(snapshot)
            if req is None:
                return Outcome.DENIED
            if self.authorize_under_lock(req) is not True:
                return Outcome.DENIED

            # Build per-operation candidate: the original operator grant and
            # prewrite hook remain mandatory, plus this exact patient proof.
            def prewrite(intent):
                return (self.authorize_under_lock(req) is True
                        and self._candidate.prewrite_check(intent) is True)

            candidate = CalendarWriteCandidate(
                self._candidate.grant, transport=self._candidate.transport,
                clock=self._candidate.clock, prewrite_check=prewrite)
            calendar = V6CalendarCandidateAdapter(
                candidate, self._resolve,
                lease_check=self._ledger.provider_lease_active_under_lock,
                enabled=True)
            return execute(req, self._gate, admission=self,
                           ledger=self._ledger, calendar=calendar)
        except Exception:
            return Outcome.PENDING
