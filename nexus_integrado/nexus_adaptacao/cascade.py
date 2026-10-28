"""NEXUS cascade coordinator for the fictitious, durable LOCAL scheduling pilot.

Cancelling a booking or moving a patient earlier produces a vacancy.  The vacancy
is journalled in the *same SQLite transaction* as the booking change, then one
compatible candidate at a time gets a PREPARED offer (never a sent message).
Replies release the next vacancy, recursively.  Duplicate replies and restarted
processes do not duplicate events.  A real calendar writer and signed messaging
transport are deliberately NOT present.

Use only together with DurableAgenda, inside its cross-process transaction lock.
This schema is additive: no changes to the historic v0.9 or scheduling state.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from contextlib import closing
from datetime import datetime
from pathlib import Path
import sqlite3
from typing import Callable

from .durable_agenda import DurableAgenda
from .pilot_slot_policy import bootstrap_single_slot, single_slot_required
from .pilot_contact_policy import bootstrap_contact_budget
from .cascade_outbox import CascadeOutbox, OutboxRetryPolicy
from .integrity import inspect_agenda, LocalIntegrityError
from .operational_safety import assert_running_in_transaction
from .rules import OfferRequest, evaluate_slot, _ensure_aware
from .workflow import Decision


@dataclass(frozen=True)
class PreparedOffer:
    vacancy_slot_id: str
    offer_id: str
    patient_token: str  # pseudonymous; never expose to other patients
    option_ids: tuple[str, ...]
    expires_at: str
    depth: int


@dataclass(frozen=True)
class CascadeResult:
    decision: dict | None
    newly_prepared: tuple[PreparedOffer, ...]
    queue: tuple[dict, ...]
    # The booleans are deliberate: confirmation is LOCAL, no false Google success.
    demo_only: bool = True
    google_written: bool = False
    messages_sent: int = 0


class CascadeEngine:
    """One-clinic, one-transaction coordinator with durable FIFO vacancy states.

    `refresh` MUST be a trusted complete availability refresh when integrating
    an external provider. In the local demo it is explicitly a no-op. Never use
    that demo refresh to confirm a real appointment.
    """

    def __init__(self, agenda: DurableAgenda, *, refresh: Callable[[datetime], None],
                 max_depth: int | None = None, retry_policy: OutboxRetryPolicy | None = None,
                 hold_uncertain_delivery: bool = False,
                 waiting_list_first: bool = False, single_slot: bool = True,
                 persist_single_slot: bool = False,
                 max_daily_contact_attempts: int | None = None,
                 offer_ttl_minutes: int = 20):
        if not isinstance(agenda, DurableAgenda):
            raise TypeError('Cascade requires a durable agenda')
        if not callable(refresh):
            raise TypeError('Explicit refresh is required')
        if type(offer_ttl_minutes) is not int or offer_ttl_minutes <= 0:
            raise ValueError('Offer lifetime must be a positive integer in minutes')
        if type(waiting_list_first) is not bool:
            raise TypeError('Explicit waitlist priority flag required')
        if type(single_slot) is not bool or type(persist_single_slot) is not bool:
            raise TypeError('Explicit boolean single-slot policy required')
        if persist_single_slot and not single_slot:
            raise ValueError('Cannot persist strict mode with a multi-option menu')
        if max_depth is not None and (type(max_depth) is not int or not 1 <= max_depth <= 128):
            raise ValueError('Invalid cascade depth')
        self.agenda = agenda
        self.refresh = refresh
        self.single_slot = single_slot
        self.offer_ttl_minutes = offer_ttl_minutes
        self.clinic = agenda.lock.clinic_id
        self.outbox = CascadeOutbox(agenda, retry_policy=retry_policy,
                                    hold_uncertain_delivery=hold_uncertain_delivery)
        with self.agenda.lock:
            db = self.agenda.lock.db
            db.execute('''CREATE TABLE IF NOT EXISTS cascade_depth_policy (
                clinic_id TEXT PRIMARY KEY,
                max_depth INTEGER NOT NULL CHECK(max_depth BETWEEN 1 AND 128))''')
            db.execute('INSERT OR IGNORE INTO cascade_depth_policy VALUES (?,?)',
                       (self.clinic, 2 if max_depth is None else max_depth))
            saved_depth = self.max_depth
            if max_depth is not None:
                if max_depth > saved_depth:
                    raise ValueError('Cannot relax a persisted cascade budget')
                if max_depth < saved_depth:
                    db.execute('UPDATE cascade_depth_policy SET max_depth=? WHERE clinic_id=?',
                               (max_depth, self.clinic))
            # Opt-in is durable and clinic scoped. Omission on restart must
            # not silently revert an enabled pilot to booked-patient priority.
            db.execute('''CREATE TABLE IF NOT EXISTS cascade_candidate_policy (
                clinic_id TEXT PRIMARY KEY,
                waiting_first INTEGER NOT NULL CHECK(waiting_first=1))''')
            if waiting_list_first:
                db.execute('INSERT OR IGNORE INTO cascade_candidate_policy VALUES (?,1)',
                           (self.clinic,))
            # Monotonic clinic opt-in. Never trust a worker's earlier in-memory
            # flag once a second worker has enabled strict one-slot invitations.
            bootstrap_single_slot(db, self.clinic, enforce=persist_single_slot)
            bootstrap_contact_budget(db, self.clinic, max_daily=max_daily_contact_attempts)
            if not single_slot and single_slot_required(db, self.clinic):
                raise ValueError('Cannot relax persisted single-slot policy')
            db.execute('''CREATE TABLE IF NOT EXISTS cascade_events (
                clinic_id TEXT NOT NULL, event_key TEXT NOT NULL,
                slot_id TEXT NOT NULL, created_at TEXT NOT NULL,
                PRIMARY KEY(clinic_id,event_key))''')
            db.execute('''CREATE TABLE IF NOT EXISTS cascade_jobs (
                clinic_id TEXT NOT NULL, slot_id TEXT NOT NULL,
                status TEXT NOT NULL, offer_id TEXT,
                source_key TEXT NOT NULL, depth INTEGER NOT NULL,
                attempts INTEGER NOT NULL DEFAULT 0, updated_at TEXT NOT NULL,
                PRIMARY KEY(clinic_id,slot_id))''')
            db.execute('''CREATE TABLE IF NOT EXISTS cascade_offer_lineage (
                clinic_id TEXT NOT NULL, offer_id TEXT NOT NULL, depth INTEGER NOT NULL,
                PRIMARY KEY(clinic_id,offer_id))''')
            self.outbox.bootstrap()

    def _single_slot_required(self):
        """Apply the current clinic policy on every queue transaction.

        Workers created before opt-in remain restricted; changing the mutable
        legacy flag cannot weaken a persisted clinic-level requirement.
        """
        return self.single_slot or single_slot_required(self.agenda.lock.db, self.clinic)

    @property
    def max_depth(self):
        """Current clinic budget, including changes made by another worker.

        None at construction inherits a persisted value (two for a new clinic).
        Constructors may tighten the budget but cannot silently relax it.
        This local policy is checked again by the existing bridge before and
        after its simulated provider call; it is not a distributed provider lock.
        """
        lock = self.agenda.lock
        acquired = lock.mutex.acquire(blocking=False)
        try:
            query = 'SELECT max_depth FROM cascade_depth_policy WHERE clinic_id=?'
            if acquired and lock.depth:
                row = lock.db.execute(query, (self.clinic,)).fetchone()
            else:
                # The bridge may own a write transaction through a different
                # DurableAgenda object. A second BEGIN IMMEDIATE would deadlock.
                # This read-only connection sees committed policy without
                # loading, rewriting or acquiring another writer on the agenda.
                uri = Path(lock.path).as_uri() + '?mode=ro'
                with closing(sqlite3.connect(uri, uri=True)) as db:
                    row = db.execute(query, (self.clinic,)).fetchone()
            if row is None:
                raise ValueError('Cascade budget has not been initialized')
            return row[0]
        finally:
            if acquired:
                lock.mutex.release()

    @classmethod
    def attach_existing_transaction(cls, agenda: DurableAgenda, *, max_depth: int | None = None):
        """Use initialized queue tables with this exact DurableAgenda transaction.

        Caller must already have bootstrapped CascadeEngine for the clinic, and
        hold ``with agenda.lock`` while using _enqueue. This method makes no DB
        connection, no outbound message and no second competing transaction.
        """
        if (not isinstance(agenda, DurableAgenda) or
                (max_depth is not None and (type(max_depth) is not int or not 1 <= max_depth <= 128))):
            raise ValueError('Invalid durable agenda or depth')
        coordinator = cls.__new__(cls)
        coordinator.agenda = agenda
        coordinator.clinic = agenda.lock.clinic_id
        if max_depth is not None and max_depth != coordinator.max_depth:
            raise ValueError('Attached coordinator must use the current cascade budget')
        coordinator.single_slot = True
        return coordinator

    def _jobs(self):
        return self.agenda.lock.db.execute(
            'SELECT slot_id,status,offer_id,source_key,depth,attempts FROM cascade_jobs '
            'WHERE clinic_id=? ORDER BY slot_id', (self.clinic,)).fetchall()

    def _set(self, slot_id, status, *, now, offer_id=None, increment=False):
        self.agenda.lock.db.execute(
            'UPDATE cascade_jobs SET status=?,offer_id=?,attempts=attempts+?,updated_at=? '
            'WHERE clinic_id=? AND slot_id=?',
            (status, offer_id, int(increment), now.isoformat(), self.clinic, slot_id))

    def _enqueue(self, slot_id, key, *, now, depth):
        if not isinstance(key, str) or not key or len(key) > 256:
            raise ValueError('Invalid event id')
        if slot_id not in self.agenda.slots:
            raise LookupError('Freed slot is unknown')
        db = self.agenda.lock.db
        event = db.execute(
            'INSERT OR IGNORE INTO cascade_events VALUES (?,?,?,?)',
            (self.clinic, key, slot_id, now.isoformat()))
        if event.rowcount == 0:
            previously = db.execute(
                'SELECT slot_id FROM cascade_events WHERE clinic_id=? AND event_key=?',
                (self.clinic, key)).fetchone()
            if not previously or previously[0] != slot_id:
                raise ValueError('Conflicting idempotency event')
            return False
        old = db.execute('SELECT offer_id,status FROM cascade_jobs WHERE clinic_id=? AND slot_id=?',
                         (self.clinic, slot_id)).fetchone()
        if old and old[1] == 'prepared' and old[0] in self.agenda.offers:
            offer = self.agenda.offers[old[0]]
            if offer.status == 'pending':
                offer.status = 'stale'
        status = 'ready' if depth <= self.max_depth else 'depth_limit'
        db.execute('''INSERT INTO cascade_jobs
            (clinic_id,slot_id,status,offer_id,source_key,depth,attempts,updated_at)
            VALUES (?,?,?,?,?,?,0,?)
            ON CONFLICT(clinic_id,slot_id) DO UPDATE SET
            status=excluded.status,offer_id=NULL,source_key=excluded.source_key,
            depth=excluded.depth,attempts=0,updated_at=excluded.updated_at''',
            (self.clinic, slot_id, status, None, key, depth, now.isoformat()))
        return True

    def _physical_status(self, slot_id, now):
        """A missing, past or blocked slot must not trigger new offers."""
        slot = self.agenda.slots.get(slot_id)
        if slot is None or slot.start <= now:
            return 'unavailable'
        if any(b.status != 'cancelled' and b.slot_id == slot_id
               for b in self.agenda.bookings.values()):
            return 'filled'
        service = self.agenda.services[slot.service_id]
        professional = self.agenda.practitioners[slot.professional_id]
        probe = OfferRequest(slot.service_id, '__cascade_probe__', True)
        eligibility = evaluate_slot(probe, service, professional, slot,
                                    self.agenda._existing(), now=now)
        if eligibility.permitted:
            return 'available'
        return 'unavailable'

    def _reconcile(self, now):
        """Repair queue state from saved offer + bookings after a restart."""
        for slot_id, status, offer_id, source, depth, attempts in self._jobs():
            if status not in ('ready', 'prepared'):
                continue
            physical = self._physical_status(slot_id, now)
            if physical != 'available':
                self._set(slot_id, physical, now=now)
                continue
            if status != 'prepared':
                continue
            offer = self.agenda.offers.get(offer_id)
            if offer is None:
                self._set(slot_id, 'ready', now=now)
            elif offer.status == 'pending' and now >= offer.expires_at:
                offer.status = 'expired'
                self._set(slot_id, 'ready', now=now)
            elif offer.status == 'pending':
                # Preferences, opt-in, bookings and published snapshots may
                # change while the patient has not responded. Do not send a
                # stale offer or leave the vacancy stuck in PREPARED.
                profile = self.agenda.patients.get(offer.patient_token)
                current = self.agenda._active_booking(offer.patient_token)
                changed_booking = ((current.booking_id if current else None)
                                   != offer.original_booking_id or
                                   (current.slot_id if current else None)
                                   != offer.original_slot_id)
                changed_snapshots = any(
                    self.agenda.slots.get(s) != offer.slot_snapshots[s]
                    for s in offer.option_ids)
                # An offer is one immutable clickable menu. Checking only the
                # vacancy which created the job is unsafe: another option in
                # the same poll might have been booked manually in Google
                # after preparation but before WhatsApp handoff. Re-evaluate
                # EVERY presented option against the refreshed full occupancy,
                # including provider, resource, date, consent and notice rules.
                # Fail the whole menu closed rather than silently presenting an
                # invalid button; a fresh offer may be generated in this cycle.
                available_now = ({s.slot_id for s in
                                  self.agenda._eligible_slots(offer.patient_token, now=now)}
                                 if profile is not None and profile.contact_authorized
                                 and not changed_booking and not changed_snapshots else set())
                within_budget = offer.original_booking_id is None or depth < self.max_depth
                compatible_menu = not self._single_slot_required() or offer.option_ids == (slot_id,)
                eligible_now = (within_budget and compatible_menu and offer.initiator == 'nexus' and
                                bool(offer.option_ids) and slot_id in offer.option_ids and
                                set(offer.option_ids).issubset(available_now))
                if not eligible_now:
                    offer.status = 'stale'
                    self._set(slot_id, 'ready', now=now)
            elif offer.status == 'accepted':
                # A patient may choose another offered slot: target remains free.
                self._set(slot_id, 'filled' if offer.selected_slot_id == slot_id else 'ready', now=now)
            elif offer.status in ('stale', 'declined', 'expired'):
                self._set(slot_id, 'ready', now=now)

    def _dispatch(self, now, max_new_offers):
        if not isinstance(max_new_offers, int) or not 0 <= max_new_offers <= 50:
            raise ValueError('Invalid number of offers')
        newly = []
        # Read in the same agenda transaction, including workers constructed
        # before another worker enabled the policy. Existing offers stay valid.
        waiting_first = self.agenda.lock.db.execute(
            'SELECT 1 FROM cascade_candidate_policy WHERE clinic_id=?',
            (self.clinic,)).fetchone() is not None
        prepared_ids = set()
        ready = [r for r in self._jobs() if r[1] == 'ready']
        ready.sort(key=lambda r: (self.agenda.slots[r[0]].start, r[4], r[0]))
        for slot_id, _, _, _, depth, _ in ready:
            if len(newly) >= max_new_offers:
                break
            physical = self._physical_status(slot_id, now)
            if physical != 'available':
                self._set(slot_id, physical, now=now)
                continue
            already_exists = set(self.agenda.offers)
            # depth counts completed automatic moves, not total bookings.
            # At the budget boundary a genuine waitlisted patient can still fill
            # the remaining vacancy. They do not free another appointment.
            offer = self.agenda.next_offer_for_vacancy(
                slot_id, now=now, allow_advancements=depth < self.max_depth,
                waiting_list_first=waiting_first,
                single_slot=self._single_slot_required(),
                ttl_minutes=self.offer_ttl_minutes)
            if offer is None:
                self._set(slot_id, 'exhausted', now=now)
                continue
            self._set(slot_id, 'prepared', now=now, offer_id=offer.offer_id, increment=True)
            prior_lineage = self.agenda.lock.db.execute(
                'SELECT 1 FROM cascade_offer_lineage WHERE clinic_id=? AND offer_id=?',
                (self.clinic,offer.offer_id)).fetchone()
            # Avoid queueing a second unsolicited message when a patient is
            # already using the interactive poll. Shared cascade offers retain
            # their existing one-record outbox instead.
            if offer.offer_id not in already_exists or prior_lineage is not None:
                self.outbox.register(offer, now=now)
            self.agenda.lock.db.execute(
                'INSERT INTO cascade_offer_lineage (clinic_id,offer_id,depth) VALUES (?,?,?) '
                'ON CONFLICT(clinic_id,offer_id) DO UPDATE SET depth=MAX(depth,excluded.depth)',
                (self.clinic, offer.offer_id, depth))
            # A single menu can satisfy several vacant-slot jobs. Prepare it
            # only once for delivery; avoid duplicate messages to one patient.
            if offer.offer_id not in prepared_ids:
                prepared_ids.add(offer.offer_id)
                newly.append(PreparedOffer(slot_id, offer.offer_id, offer.patient_token,
                                           offer.option_ids, offer.expires_at.isoformat(), depth))
        return tuple(newly)

    def _snapshot(self):
        return tuple({'slot_id': s, 'status': status, 'offer_id': offer,
                      'depth': depth, 'attempts': attempts}
                     for s, status, offer, _, depth, attempts in self._jobs())

    def _cycle(self, now, *, decision=None, max_new_offers=10):
        self._reconcile(now)
        self.outbox.reconcile(now=now)
        prepared = self._dispatch(now, max_new_offers)
        return CascadeResult(asdict(decision) if decision is not None else None,
                             prepared, self._snapshot())

    def cancel(self, booking_id: str, *, now: datetime, max_new_offers: int = 10):
        """An explicitly authorized cancellation; the freed slot is journalled."""
        _ensure_aware(now)
        with self.agenda.lock:
            assert_running_in_transaction(self.agenda)
            self.refresh(now)
            if not isinstance(booking_id, str) or not booking_id:
                raise ValueError('Booking required')
            booking = self.agenda.bookings[booking_id]
            was_cancelled = booking.status == 'cancelled'
            freed = self.agenda.confirm_cancel(booking_id, now=now)
            if not was_cancelled:
                self._enqueue(freed, 'cancel:' + booking_id, now=now, depth=0)
            return self._cycle(now, max_new_offers=max_new_offers)

    def respond(self, offer_id: str, selected_slot_id: str | None, *, now: datetime,
                max_new_offers: int = 10):
        """One atomic reply, queue transition and creation of the next offer."""
        _ensure_aware(now)
        with self.agenda.lock:
            assert_running_in_transaction(self.agenda)
            self.refresh(now)
            # Fail closed before a NEW local confirmation if persisted state
            # already contains double bookings, broken cascade refs or leases.
            # Declines and duplicate completed replies remain available for
            # recovery. This does not verify a live Google calendar.
            offer = self.agenda.offers.get(offer_id)
            if selected_slot_id is not None and offer is not None and offer.status == 'pending':
                # A reply can arrive *before* tick/reconciliation notices a
                # newly persisted clinic-wide one-slot policy.
                if (offer.initiator == 'nexus' and self._single_slot_required()
                        and len(offer.option_ids) != 1):
                    offer.status = 'stale'
                    return self._cycle(now, decision=Decision('rejected', 'single_slot_policy'),
                                       max_new_offers=max_new_offers)
                if inspect_agenda(self.agenda)['issues']:
                    raise LocalIntegrityError('Local consistency review required')
                lineage = self.agenda.lock.db.execute(
                    'SELECT depth FROM cascade_offer_lineage WHERE clinic_id=? AND offer_id=?',
                    (self.clinic, offer_id)).fetchone()
                if (offer.initiator == 'nexus' and offer.original_booking_id is not None
                        and lineage and lineage[0] >= self.max_depth):
                    offer.status = 'stale'
                    return self._cycle(now, decision=Decision('rejected','limite_cascata'),
                                       max_new_offers=max_new_offers)
            decision = self.agenda.respond(offer_id, selected_slot_id, now=now)
            if decision.status == 'confirmed' and decision.freed_slot_id:
                saved = self.agenda.lock.db.execute(
                    'SELECT depth FROM cascade_offer_lineage WHERE clinic_id=? AND offer_id=?',
                    (self.clinic, offer_id)).fetchone()
                parent = saved[0] if saved else 0
                self._enqueue(decision.freed_slot_id, 'move:' + offer_id,
                              now=now, depth=(parent + 1 if offer.initiator == 'nexus' else 0))
            return self._cycle(now, decision=decision, max_new_offers=max_new_offers)

    def tick(self, *, now: datetime, max_new_offers: int = 10):
        """Local dry-run queue pump; nothing is sent to any patient."""
        _ensure_aware(now)
        with self.agenda.lock:
            assert_running_in_transaction(self.agenda)
            self.refresh(now)
            return self._cycle(now, max_new_offers=max_new_offers)

    def retry_exhausted(self, slot_id: str, *, now: datetime):
        """Operator-triggered retry after new waitlist entries or changed rules."""
        _ensure_aware(now)
        with self.agenda.lock:
            assert_running_in_transaction(self.agenda)
            row = self.agenda.lock.db.execute(
                'SELECT status FROM cascade_jobs WHERE clinic_id=? AND slot_id=?',
                (self.clinic, slot_id)).fetchone()
            if row is None or row[0] not in ('exhausted', 'unavailable'):
                raise ValueError('Only an exhausted or unavailable vacancy can be retried')
            self.refresh(now)
            self._set(slot_id, 'ready', now=now)
            return self._cycle(now)

    def claim_outbox(self, *, now: datetime, max_items: int = 10, lease_seconds: int = 120):
        """Lease durable offer handoffs for a future sender (NO sending here)."""
        _ensure_aware(now)
        with self.agenda.lock:
            assert_running_in_transaction(self.agenda)
            self.refresh(now)
            self._cycle(now, max_new_offers=0)
            return self.outbox.claim(now=now,max_items=max_items,lease_seconds=lease_seconds)

    def preflight_handoff(self, offer_id: str, claim_token: str, *, now: datetime):
        """Read and validate a queued dispatch lease immediately before a send."""
        _ensure_aware(now)
        with self.agenda.lock:
            assert_running_in_transaction(self.agenda)
            self.refresh(now)
            self._cycle(now, max_new_offers=0)
            return self.outbox.preflight(offer_id,claim_token,now=now)

    def acknowledge_handoff(self, offer_id: str, claim_token: str, *, now: datetime):
        _ensure_aware(now)
        with self.agenda.lock:
            assert_running_in_transaction(self.agenda)
            self.refresh(now)
            self._cycle(now, max_new_offers=0)
            return self.outbox.acknowledge(offer_id,claim_token,now=now)

    def release_handoff(self, offer_id: str, claim_token: str, *, now: datetime):
        _ensure_aware(now)
        with self.agenda.lock:
            assert_running_in_transaction(self.agenda)
            self.refresh(now)
            self._cycle(now,max_new_offers=0)
            return self.outbox.release(offer_id,claim_token,now=now)

    def outbox_status(self, *, now: datetime):
        _ensure_aware(now)
        with self.agenda.lock:
            self.refresh(now)
            self._cycle(now,max_new_offers=0)
            return self.outbox.stats()
