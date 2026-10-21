"""Offline booking confirmation gateway: DurableAgenda <-> CalendarSaga mock.

It deliberately supports *only new bookings*. Advancing, cancelling and moving
existing appointments requires a separately proven multi-event transaction.
No route is published by default. There is no real Google/WhatsApp transport.

Critical order:
  1. Validate a click, persist immutable request and INTERNAL slot hold atomically.
  2. Submit an idempotent simulated external create using CalendarSaga.
  3. Re-read external mirror, and atomically confirm the local booking / clear hold.
  4. Any ambiguity requires human review and the hold stays blocked.

The two SQLite files cannot commit atomically; a real Google write would require
an independently reviewed protocol and provider-specific recovery guarantees.
"""
from __future__ import annotations
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timedelta
import hashlib
import json
import sqlite3

from .calendar_saga import CalendarSaga, SagaCommand, SagaRejected
from .durable_agenda import DurableAgenda
from .rules import Appointment, _ensure_aware
from .integrity import inspect_agenda
from .operational_safety import assert_running_in_transaction


class BridgeRejected(ValueError):
    """Unsafe operation, unsupported move or reused immutable request identity."""


class BridgeInterruption(RuntimeError):
    """Deterministic fault injection after simulated external commit."""


class _FinalizationConflict(Exception):
    pass


@dataclass(frozen=True)
class BridgeProgress:
    request_id: str
    status: str  # requested / pending_external / confirmed / review_required
    booking_id: str | None = None
    reason: str | None = None
    demo_only: bool = True
    google_written: bool = False
    messages_sent: int = 0


class BookingBridge:
    """Separate, opt-in mock gateway; identity always pinned to one clinic."""

    def __init__(self, agenda_path, clinic_id: str, saga: CalendarSaga):
        if type(saga) is not CalendarSaga:
            raise BridgeRejected('Only the offline CalendarSaga is supported')
        if not isinstance(clinic_id, str) or not clinic_id.strip() or len(clinic_id) > 128:
            raise BridgeRejected('Invalid clinic')
        self.path = str(agenda_path)
        self.clinic = clinic_id
        self.saga = saga
        if str(self.saga.path) == str(self.path):
            raise BridgeRejected('Agenda and saga must not use the same SQLite database')
        agenda = self._agenda()
        with agenda.lock:
            agenda.lock.db.execute('''CREATE TABLE IF NOT EXISTS booking_bridge (
                clinic_id TEXT NOT NULL, request_id TEXT NOT NULL,
                offer_id TEXT NOT NULL, slot_id TEXT NOT NULL,
                patient_token TEXT NOT NULL, command_json TEXT NOT NULL,
                accepted_at TEXT NOT NULL,
                status TEXT NOT NULL CHECK(status IN
                    ('requested','pending_external','confirmed','review_required')),
                booking_id TEXT, reason TEXT,
                PRIMARY KEY(clinic_id,request_id),
                UNIQUE(clinic_id,offer_id))''')
            agenda.lock.db.execute('''CREATE INDEX IF NOT EXISTS booking_bridge_patient
                ON booking_bridge(clinic_id,patient_token,status)''')

    def _agenda(self):
        return DurableAgenda.open(self.path, self.clinic)

    @staticmethod
    def _identifier(value):
        if not isinstance(value, str) or not value.strip() or len(value) > 128:
            raise BridgeRejected('Invalid identifier')
        return value

    def _row(self, agenda, request_id):
        return agenda.lock.db.execute('''SELECT offer_id,slot_id,patient_token,command_json,
            accepted_at,status,booking_id,reason FROM booking_bridge
            WHERE clinic_id=? AND request_id=?''', (self.clinic,request_id)).fetchone()

    def status(self, request_id):
        self._identifier(request_id)
        agenda=self._agenda()
        with agenda.lock:
            row=self._row(agenda,request_id)
        if not row:
            raise LookupError('Request not found in selected clinic')
        return BridgeProgress(request_id, row[5],row[6],row[7])

    def stage(self, offer_id: str, slot_id: str, request_id: str, *, now: datetime):
        """Accept one click, acquire durable hold, but NEVER claim confirmation."""
        for value in (offer_id,slot_id,request_id):
            self._identifier(value)
        _ensure_aware(now)
        agenda = self._agenda()
        # External revision is frozen into the command; stale revision fails closed.
        # Obtain outside local transaction; external write is NEVER under its lock.
        with agenda.lock:
            assert_running_in_transaction(agenda)
            slot=agenda.slots.get(slot_id)
            if not slot:
                raise BridgeRejected('Unknown slot')
            # Freeze the exact slot whose calendar revision is about to be
            # read outside the local transaction. A concurrent operator can
            # edit the slot (even updating its offer snapshot) in that gap.
            source_slot=slot
            calendar_id='cal-' + hashlib.sha256((self.clinic+'\0'+slot.professional_id+
                         '\0'+slot.unit_id).encode()).hexdigest()[:48]
        revision=self.saga.provider.revision(calendar_id)
        event_id='evt-' + hashlib.sha256((self.clinic+'\0'+request_id).encode()).hexdigest()[:48]
        with agenda.lock:
            assert_running_in_transaction(agenda)
            prior=self._row(agenda,request_id)
            if prior:
                if prior[0] != offer_id or prior[1] != slot_id:
                    raise BridgeRejected('Request ID reused with a different click')
                if prior[5] != 'requested':
                    return BridgeProgress(request_id, prior[5],prior[6],prior[7])
            if agenda.slots.get(slot_id) != source_slot:
                raise BridgeRejected('Slot changed while provider revision was read')
            row=agenda.lock.db.execute('''SELECT request_id FROM booking_bridge
                WHERE clinic_id=? AND offer_id=?''',(self.clinic,offer_id)).fetchone()
            if row and row[0] != request_id:
                raise BridgeRejected('Offer already staged with another request')
            if inspect_agenda(agenda)['status']!='consistent_local_state':
                raise BridgeRejected('Scheduling integrity review required')
            offer=agenda.offers.get(offer_id)
            if not offer or offer.status!='pending' or slot_id not in offer.option_ids:
                raise BridgeRejected('Pending offered option required')
            if now >= offer.expires_at:
                raise BridgeRejected('Offer already expired')
            if offer.original_booking_id is not None:
                raise BridgeRejected('Advances require protected two-event choreography')
            patient=agenda.patients.get(offer.patient_token)
            if not patient or not patient.contact_authorized or not patient.waiting_for_new_appointment:
                raise BridgeRejected('Patient is not eligible for a new appointment')
            if agenda._active_booking(offer.patient_token):
                raise BridgeRejected('Active appointment already exists')
            if agenda.slots.get(slot_id)!=offer.slot_snapshots.get(slot_id):
                raise BridgeRejected('Slot snapshot changed')
            if slot_id not in {x.slot_id for x in agenda._eligible_slots(offer.patient_token,now=now)}:
                raise BridgeRejected('Slot no longer eligible')
            pending=agenda.lock.db.execute('''SELECT 1 FROM booking_bridge
                WHERE clinic_id=? AND patient_token=? AND status IN
                ('pending_external','review_required') AND request_id != ? LIMIT 1''',
                (self.clinic,offer.patient_token,request_id)).fetchone()
            if pending:
                raise BridgeRejected('Patient has pending or disputed request')
            slot=agenda.slots[slot_id]
            service=agenda.services[slot.service_id]
            # The mock provider stores the clinical service length rather than the
            # available slot boundary; they can differ.
            end=slot.start+timedelta(minutes=service.duration_minutes)
            command=SagaCommand(self.clinic,request_id,'create',calendar_id,event_id,
                                slot.professional_id,slot.unit_id,slot.start,end,revision)
            hold_id='bridge-'+hashlib.sha256((self.clinic+'\0'+request_id).encode()).hexdigest()[:48]
            agenda.internal_holds[hold_id]=Appointment(
                hold_id,offer.patient_token,slot.professional_id,slot.unit_id,
                slot.start,end,slot.resource_ids,
                service.buffer_before_minutes,service.buffer_after_minutes)
            offer.status='awaiting_external'
            if prior:
                agenda.lock.db.execute('''UPDATE booking_bridge SET command_json=?,
                    status='pending_external' WHERE clinic_id=? AND request_id=? AND status='requested' ''',
                    (self.saga._serialize(command),self.clinic,request_id))
            else:
                agenda.lock.db.execute('''INSERT INTO booking_bridge VALUES
                    (?,?,?,?,?,?,?, 'pending_external',NULL,NULL)''',
                    (self.clinic,request_id,offer_id,slot_id,offer.patient_token,
                     self.saga._serialize(command),now.isoformat()))
        return self.status(request_id)

    def request(self, offer_id: str, slot_id: str, request_id: str, *, now: datetime):
        """Record a one-click request WITHOUT reserving or confirming the slot.

        Calling stage() rechecks eligibility and upgrades it to a held request.
        """
        for value in (offer_id,slot_id,request_id):
            self._identifier(value)
        _ensure_aware(now)
        agenda=self._agenda()
        with agenda.lock:
            assert_running_in_transaction(agenda)
            prior=self._row(agenda,request_id)
            if prior:
                if prior[0]!=offer_id or prior[1]!=slot_id:
                    raise BridgeRejected('Request identity reused for another click')
                return BridgeProgress(request_id,prior[5],prior[6],prior[7])
            existing=agenda.lock.db.execute('''SELECT 1 FROM booking_bridge
                WHERE clinic_id=? AND offer_id=?''',(self.clinic,offer_id)).fetchone()
            if existing:
                raise BridgeRejected('Offer belongs to another request')
            offer=agenda.offers.get(offer_id)
            if (not offer or offer.status!='pending' or slot_id not in offer.option_ids
                or now>=offer.expires_at or offer.original_booking_id is not None):
                raise BridgeRejected('Valid new-appointment click required')
            patient=agenda.patients.get(offer.patient_token)
            if not patient or not patient.contact_authorized or not patient.waiting_for_new_appointment:
                raise BridgeRejected('Patient not eligible')
            if slot_id not in {x.slot_id for x in agenda._eligible_slots(offer.patient_token,now=now)}:
                raise BridgeRejected('Slot unavailable')
            pending=agenda.lock.db.execute('''SELECT 1 FROM booking_bridge WHERE
                clinic_id=? AND patient_token=? AND status IN
                ('requested','pending_external','review_required') LIMIT 1''',
                (self.clinic,offer.patient_token)).fetchone()
            if pending:
                raise BridgeRejected('Patient has another unfinished request')
            agenda.lock.db.execute('''INSERT INTO booking_bridge VALUES
                (?,?,?,?,?, ?, ?, 'requested',NULL,NULL)''',
                (self.clinic,request_id,offer_id,slot_id,offer.patient_token,
                 '{}',now.isoformat()))
        return self.status(request_id)

    def _set_review(self, request_id, reason):
        agenda=self._agenda()
        with agenda.lock:
            agenda.lock.db.execute('''UPDATE booking_bridge
                SET status='review_required',reason=? WHERE clinic_id=? AND request_id=?
                AND status='pending_external' ''',(reason,self.clinic,request_id))
        return self.status(request_id)

    def process(self, request_id, *, interrupt_at=None):
        self._identifier(request_id)
        if interrupt_at not in (None,'before_external','after_external',
                                'after_receipt','before_local_commit','after_saga'):
            raise ValueError('Invalid interruption stage')
        agenda=self._agenda()
        with agenda.lock:
            assert_running_in_transaction(agenda)
            row=self._row(agenda,request_id)
        if not row:
            raise LookupError('Request not found')
        if row[5]!='pending_external':
            return self.status(request_id)
        try:
            command=self.saga._deserialize(row[3])
        except (ValueError, TypeError, KeyError, OverflowError):
            return self._set_review(request_id,'MALFORMED_COMMAND')
        if command.clinic_id != self.clinic or command.request_id!=request_id:
            return self._set_review(request_id,'COMMAND_IDENTITY_MISMATCH')
        # The durable command is not a trusted external instruction. Rebind
        # its calendar, event ID and immutable time interval to the accepted
        # clinic/slot BEFORE allowing any mock provider mutation. This guards
        # against corrupted SQLite rows and mistaken adapter composition.
        binding_error=None
        with agenda.lock:
            live=self._row(agenda,request_id)
            if live[5] != 'pending_external':
                return BridgeProgress(request_id,live[5],live[6],live[7])
            original_slot=agenda.slots.get(live[1])
            if original_slot is None:
                binding_error='COMMAND_SLOT_MISSING'
            else:
                original_service=agenda.services.get(original_slot.service_id)
                expected_calendar='cal-'+hashlib.sha256((self.clinic+'\0'+
                    original_slot.professional_id+'\0'+original_slot.unit_id).encode()).hexdigest()[:48]
                expected_event='evt-'+hashlib.sha256((self.clinic+'\0'+request_id).encode()).hexdigest()[:48]
                expected_end=(original_slot.start+timedelta(
                    minutes=original_service.duration_minutes)) if original_service else None
                if (command.operation!='create' or command.calendar_id!=expected_calendar
                        or command.event_id!=expected_event
                        or command.professional_id!=original_slot.professional_id
                        or command.unit_id!=original_slot.unit_id
                        or command.start!=original_slot.start or command.end!=expected_end
                        or command.expected_event_version is not None):
                    binding_error='COMMAND_SLOT_BINDING_MISMATCH'
        # Never open a new SQLite connection (via _set_review) while still
        # holding the durable agenda's BEGIN IMMEDIATE write transaction.
        if binding_error is not None:
            return self._set_review(request_id,binding_error)
        # A staged request may be replayed much later, after patient consent,
        # offer state, or its protective hold has changed. Revalidate BEFORE
        # the first/retried mock provider CREATE, not only after it commits.
        # An already recorded external receipt/commit must instead proceed to
        # mirror reconciliation: the external action may already have happened.
        try:
            saga_state=self.saga.status(self.clinic,request_id).status
        except LookupError:
            saga_state=None
        prewrite_error=None
        try:
            accepted=datetime.fromisoformat(row[4])
            _ensure_aware(accepted)
        except (TypeError, ValueError, OverflowError):
            accepted=None
            prewrite_error='INVALID_ACCEPTED_AT'
        if saga_state in (None,'pending') and prewrite_error is None:
            with agenda.lock:
                latest=self._row(agenda,request_id)
                if latest[5] != 'pending_external':
                    return BridgeProgress(request_id,latest[5],latest[6],latest[7])
                offer=agenda.offers.get(latest[0])
                slot=agenda.slots.get(latest[1])
                service=agenda.services.get(slot.service_id) if slot else None
                patient=agenda.patients.get(latest[2])
                hold_id='bridge-'+hashlib.sha256((self.clinic+'\0'+request_id).encode()).hexdigest()[:48]
                held=agenda.internal_holds.get(hold_id)
                if (offer is None or slot is None or service is None or
                    offer.status!='awaiting_external' or
                    offer.patient_token!=latest[2] or
                    offer.original_booking_id is not None or
                    latest[1] not in offer.option_ids or
                    offer.slot_snapshots.get(latest[1])!=slot or
                    not offer.created_at<=accepted<offer.expires_at):
                    prewrite_error='PREWRITE_OFFER_INVALID'
                elif (patient is None or not patient.contact_authorized or
                      not patient.waiting_for_new_appointment or
                      agenda._active_booking(latest[2]) is not None):
                    prewrite_error='PREWRITE_PATIENT_INELIGIBLE'
                else:
                    expected_hold=Appointment(
                        hold_id,latest[2],slot.professional_id,slot.unit_id,
                        slot.start,slot.start+timedelta(minutes=service.duration_minutes),
                        slot.resource_ids,service.buffer_before_minutes,
                        service.buffer_after_minutes)
                    if held!=expected_hold:
                        prewrite_error='PREWRITE_HOLD_MISMATCH'
        # Do not open a second SQLite write connection under agenda.lock.
        # A disputed external outcome keeps its local hold for human review.
        if prewrite_error is not None:
            return self._set_review(request_id,prewrite_error)
        saga_stage = None if interrupt_at=='after_saga' else interrupt_at
        # Caller may retry after an ambiguous timeout using the same request ID.
        # A journal already bound to DIFFERENT immutable command must be
        # quarantined, not crash the entire clinic's manual recovery batch.
        # Never forge a new request key or retry with a modified payload.
        try:
            progress=self.saga.submit(command,interrupt_at=saga_stage)
        except SagaRejected:
            return self._set_review(request_id,'SAGA_COMMAND_REJECTED')
        if progress.status=='review_required':
            return self._set_review(request_id,'EXTERNAL_REVIEW_REQUIRED')
        if progress.status!='committed':
            return self.status(request_id)
        if interrupt_at=='after_saga':
            raise BridgeInterruption('Crash after external commit before local confirmation')
        try:
            with agenda.lock:
                assert_running_in_transaction(agenda)
                row=self._row(agenda,request_id)
                if row[5]!='pending_external':
                    return BridgeProgress(request_id,row[5],row[6],row[7])
                offer_id,slot_id,patient,_,accepted_at,_,_,_=row
                offer=agenda.offers.get(offer_id)
                slot=agenda.slots.get(slot_id)
                hold_id='bridge-'+hashlib.sha256((self.clinic+'\0'+request_id).encode()).hexdigest()[:48]
                hold=agenda.internal_holds.get(hold_id)
                mirrored=self.saga.mirror(self.clinic,command.calendar_id,command.event_id)
                state=self.saga.provider.event_state(command.calendar_id,command.event_id)
                if (not slot or not offer or offer.status!='awaiting_external' or
                    offer.patient_token!=patient or slot!=offer.slot_snapshots.get(slot_id)
                    or not hold or hold.patient_token!=patient or
                    not mirrored or mirrored[5]!=1 or
                    state!=(mirrored[0],mirrored[1],mirrored[2],mirrored[3],mirrored[4],mirrored[5]) or
                    mirrored[:4]!=(slot.professional_id,slot.unit_id,
                                    command.start.isoformat(),command.end.isoformat())):
                    raise _FinalizationConflict('BRIDGE_MIRROR_DIVERGED')
                agenda.internal_holds.pop(hold_id)
                offer.status='pending'
                decision=agenda.respond(offer_id,slot_id,now=datetime.fromisoformat(accepted_at))
                if decision.status!='confirmed':
                    raise _FinalizationConflict('LOCAL_CONFIRMATION_REJECTED')
                agenda.lock.db.execute('''UPDATE booking_bridge
                    SET status='confirmed',booking_id=? WHERE clinic_id=? AND request_id=?
                    AND status='pending_external' ''',
                    (decision.booking_id,self.clinic,request_id))
                # A prepared cascade offer can be satisfied by this booking;
                # reconcile the queue in the SAME local transaction so an
                # integrity check never sees a stale prepared entry after commit.
                has_cascade=agenda.lock.db.execute('''SELECT 1 FROM sqlite_master
                    WHERE type='table' AND name='cascade_jobs' ''').fetchone()
                if has_cascade:
                    from .cascade import CascadeEngine
                    CascadeEngine.attach_existing_transaction(agenda)._reconcile(
                        datetime.fromisoformat(accepted_at))
                return BridgeProgress(request_id,'confirmed',decision.booking_id)
        except _FinalizationConflict as exc:
            # Exception rolls back both the booking and hold removal.
            return self._set_review(request_id,str(exc))

    def submit(self, offer_id, slot_id, request_id, *, now, interrupt_at=None):
        self.request(offer_id,slot_id,request_id,now=now)
        self.stage(offer_id,slot_id,request_id,now=now)
        return self.process(request_id,interrupt_at=interrupt_at)

    def recover(self, *, limit=100):
        if type(limit) is not int or not 1 <= limit <= 1000:
            raise ValueError('Invalid batch limit')
        agenda=self._agenda()
        with agenda.lock:
            ids=[x[0] for x in agenda.lock.db.execute('''SELECT request_id
                FROM booking_bridge WHERE clinic_id=? AND status='pending_external'
                ORDER BY rowid LIMIT ?''',(self.clinic,limit)).fetchall()]
        results=[]
        for request_id in ids:
            try:
                results.append(self.process(request_id))
            except (OSError,sqlite3.Error,TimeoutError):
                # Unknown outcome stays pending. Do not claim success.
                results.append(self.status(request_id))
        return tuple(results)

    def summary(self):
        agenda=self._agenda()
        with agenda.lock:
            return dict(agenda.lock.db.execute('''SELECT status,COUNT(*)
                FROM booking_bridge WHERE clinic_id=? GROUP BY status''',
                (self.clinic,)).fetchall())
