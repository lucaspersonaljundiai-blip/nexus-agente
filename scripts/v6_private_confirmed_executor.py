"""TEST-only private executor joining durable WhatsApp confirmation to Calendar.

This is the *only* proposed V6 pilot entrypoint for provider WRITE. It never
loads credentials, starts a service, deploys, sends WhatsApp, or connects at
import. Trusted host injects a pre-existing isolated PostgreSQL connection,
an authorized test-calendar candidate and live professional/operator approval.
The public webhook must never call the low-level booking executor directly.
"""
import hashlib
import re
from datetime import datetime

from nexus_integrado.nexus_adaptacao.calendar_write_candidate import (
    CalendarWriteCandidate, WriteIntent,
)
from .v6_calendar_candidate_adapter import V6CalendarCandidateAdapter
from .v6_independent_booking import Request, Outcome, execute
from .v6_independent_gate import V6WriteGate
from .v6_pg_ledger import V6PgStore
from .v6_pg_offer_store import V6PgOfferStore, StoredOffer
from .v6_fresh_prewrite_availability import V6FinalSlotReadAuthority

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
                 final_slot_authority=None, enabled=False):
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
                or gate.calendar_id != ledger._binding[2]
                or (enabled and (
                    type(final_slot_authority) is not V6FinalSlotReadAuthority
                    or final_slot_authority._calendar != gate.calendar_id
                    or final_slot_authority._slot.professional_id !=
                        candidate.grant.professional_id
                    or final_slot_authority._slot.unit_id !=
                        candidate.grant.unit_id))):
            raise PermissionError("Trusted V6 private runtime required")
        self._offers = offer_store
        self._ledger = ledger
        self._gate = gate
        self._candidate = candidate
        self._resolve = intent_for_request
        self._approval = professional_authority
        self._availability = final_slot_authority
        self._offer_ref = offer_ref
        self._enabled = enabled

    def _matching_proof(self, req):
        if self._enabled is not True or type(req) is not Request:
            return None
        snapshot = self._offers.current(self._offer_ref)
        if snapshot is None:
            return None
        return snapshot if confirmed_request(snapshot) == req else None

    @staticmethod
    def _selected_time_matches(snapshot, intent):
        """Bind actual Calendar start to the ISO timestamp shown at click 1.

        Slot identifiers and event IDs alone do not prove that the patient
        confirmed the *time* being written. Reject non-ISO display labels:
        a safe private host must persist a canonical aware ISO slot time.
        """
        if type(snapshot) is not StoredOffer or type(intent) is not WriteIntent:
            return False
        matching = [label for slot, label in snapshot.offer.options
                    if slot == snapshot.selected_slot]
        if len(matching) != 1 or type(matching[0]) is not str:
            return False
        try:
            offered_time = datetime.fromisoformat(matching[0])
            return (offered_time.tzinfo is not None
                    and offered_time.utcoffset() is not None
                    and type(intent.start) is datetime
                    and intent.start.tzinfo is not None
                    and intent.start.utcoffset() is not None
                    and offered_time == intent.start)
        except (ValueError, TypeError, OverflowError):
            return False

    def authorize_under_lock(self, req):
        """Fresh database proof + independent professional/operator authority.

        Called before a booking claim, after prewrite commit, and again at
        Calendar's actual prewrite guard. A revoked grant always fails closed.
        """
        try:
            snapshot = self._matching_proof(req)
            return (snapshot is not None
                    and self._selected_time_matches(snapshot, self._resolve(req))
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
                # Match the *exact* intent about to reach Google to the
                # currently persisted patient-selected time, not merely to
                # a cached resolver result from before the remote GET.
                current = self._matching_proof(req)
                return (current is not None
                        and self._selected_time_matches(current, intent)
                        and self.authorize_under_lock(req) is True
                        and self._candidate.prewrite_check(intent) is True
                        # Always read the Google BUSY window again immediately
                        # before POST. The private provider lease stays active.
                        and self._availability(req, current, intent) is True)

            candidate = CalendarWriteCandidate(
                self._candidate.grant, transport=self._candidate.transport,
                clock=self._candidate.clock, prewrite_check=prewrite)
            calendar = V6CalendarCandidateAdapter(
                candidate, self._resolve,
                lease_check=self._ledger.provider_lease_active_under_lock,
                enabled=True)
            def precheck(request):
                latest = self._matching_proof(request)
                return (
                    latest is not None
                    and self._selected_time_matches(
                        latest, self._resolve(request))
                    and self._availability(
                        request, latest, self._resolve(request)) is True
                )

            return execute(req, self._gate, admission=self,
                           ledger=self._ledger, calendar=calendar,
                           fresh_slot_precheck=precheck)
        except Exception:
            return Outcome.PENDING
