"""OFFLINE protected rescheduling of an already-proven mock-calendar event.

The original confirmed booking remains occupied until a single idempotent mock
calendar `move` is verified and the local booking changes in one SQLite commit.
Only appointments previously created by the protected BookingBridge are eligible;
unknown/imported appointments and cross-professional moves fail closed.
Automatic offers can only advance a visit. A trusted patient-requested offer
may also postpone it, using the same durable hold, event binding and recovery.

No real Google/WhatsApp adapter, web endpoint, automatic messages or compensation.
Two databases are not a distributed transaction: ambiguous states keep the target
hold and original booking until human reconciliation.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
import hashlib
import sqlite3

from .booking_bridge import BookingBridge, BridgeRejected, BridgeInterruption
from .calendar_saga import CalendarSaga, SagaCommand
from .cascade import CascadeEngine
from .pilot_slot_policy import automatic_menu_allowed
from .durable_agenda import DurableAgenda
from .integrity import inspect_agenda
from .operational_safety import assert_running_in_transaction
from .rules import Appointment, _ensure_aware


class AdvanceRejected(BridgeRejected):
    pass


class _UnsafeFinalize(Exception):
    pass


@dataclass(frozen=True)
class AdvanceProgress:
    request_id: str
    status: str  # pending_external / confirmed / review_required
    booking_id: str | None = None
    freed_slot_id: str | None = None
    reason: str | None = None
    demo_only: bool = True
    google_written: bool = False
    messages_sent: int = 0


class AdvanceBridge:
    """Clinic-isolated, opt-in mock-only rescheduling coordinator.

    Cascade release is journalled *in the same local transaction* that changes
    the booking. Any offer preparation occurs later via a separate explicit tick.
    """

    def __init__(self, agenda_path, clinic_id: str, saga: CalendarSaga):
        if type(saga) is not CalendarSaga:
            raise AdvanceRejected('Only offline CalendarSaga supported')
        self.bookings = BookingBridge(agenda_path, clinic_id, saga)
        self.path = self.bookings.path
        self.clinic = self.bookings.clinic
        self.saga = saga
        self.cascade = CascadeEngine(self._agenda(), refresh=lambda now: None)
        agenda=self._agenda()
        with agenda.lock:
            agenda.lock.db.execute('''CREATE TABLE IF NOT EXISTS advance_bridge (
                clinic_id TEXT NOT NULL,request_id TEXT NOT NULL,
                offer_id TEXT NOT NULL, booking_id TEXT NOT NULL,
                patient_token TEXT NOT NULL, from_slot TEXT NOT NULL,
                to_slot TEXT NOT NULL, command_json TEXT NOT NULL,
                accepted_at TEXT NOT NULL,
                status TEXT NOT NULL CHECK(status IN
                   ('pending_external','confirmed','review_required')),
                reason TEXT,
                PRIMARY KEY(clinic_id,request_id),UNIQUE(clinic_id,offer_id))''')
            agenda.lock.db.execute('''CREATE INDEX IF NOT EXISTS advance_bridge_booking
                ON advance_bridge (clinic_id,booking_id,status)''')

    def _agenda(self):
        return DurableAgenda.open(self.path, self.clinic)

    def _row(self, agenda, request_id):
        return agenda.lock.db.execute('''SELECT offer_id,booking_id,patient_token,
            from_slot,to_slot,command_json,accepted_at,status,reason
            FROM advance_bridge WHERE clinic_id=? AND request_id=?''',
            (self.clinic,request_id)).fetchone()

    @staticmethod
    def _progress(request_id, row):
        return AdvanceProgress(request_id,row[7],row[1] if row[7]=='confirmed' else None,
            row[3] if row[7]=='confirmed' else None,row[8])

    def status(self, request_id):
        BookingBridge._identifier(request_id)
        agenda=self._agenda()
        with agenda.lock:
            row=self._row(agenda,request_id)
        if row is None:
            raise LookupError('Advance request not found in this clinic')
        return self._progress(request_id,row)

    def _origin_command(self,agenda,booking_id):
        # Find the PROVEN event behind this particular local booking. The latest
        # confirmed advance, if any, must match its current local slot.
        row=agenda.lock.db.execute('''SELECT command_json,to_slot FROM advance_bridge
            WHERE clinic_id=? AND booking_id=? AND status='confirmed'
            ORDER BY rowid DESC LIMIT 1''',(self.clinic,booking_id)).fetchone()
        if row:
            return self.saga._deserialize(row[0]),row[1]
        row=agenda.lock.db.execute('''SELECT command_json,slot_id FROM booking_bridge
            WHERE clinic_id=? AND booking_id=? AND status='confirmed'
            ORDER BY rowid DESC LIMIT 1''',(self.clinic,booking_id)).fetchone()
        if row:
            return self.saga._deserialize(row[0]),row[1]
        raise AdvanceRejected('Original booking has no verified external binding')

    def stage(self, offer_id, to_slot, request_id, *, now: datetime, _authorize=None):
        # Optional trusted host guard, executed inside the SAME transaction as
        # staging/replay. Not an HTTP parameter or authentication implementation.
        for v in (offer_id,to_slot,request_id):
            BookingBridge._identifier(v)
        _ensure_aware(now)
        agenda=self._agenda()
        # Saga identities are shared by creates and moves. An advance must not
        # stage a hold under an ID already used by another mock operation.
        with agenda.lock:
            assert_running_in_transaction(agenda)
            known=self._row(agenda,request_id)
        if known is None:
            try:
                self.saga.status(self.clinic,request_id)
            except LookupError:
                pass
            else:
                raise AdvanceRejected('Request identity already used by calendar journal')
        # Prepare calendar context outside the main local write transaction.
        with agenda.lock:
            assert_running_in_transaction(agenda)
            prior=self._row(agenda,request_id)
            if prior:
                if prior[0]!=offer_id or prior[4]!=to_slot:
                    raise AdvanceRejected('Request ID reused for different click')
                if _authorize is not None:
                    _authorize(agenda, replay=True)
                return self._progress(request_id,prior)
            offer=agenda.offers.get(offer_id)
            if not offer or offer.original_booking_id is None:
                raise AdvanceRejected('Only offers for existing bookings can advance')
            original=self._origin_command(agenda,offer.original_booking_id)
            current=agenda.bookings.get(offer.original_booking_id)
            if not current or current.slot_id != original[1]:
                raise AdvanceRejected('Booking no longer matches proven event binding')
            previous=agenda.slots[current.slot_id]
            target=agenda.slots.get(to_slot)
            if not target:
                raise AdvanceRejected('Unknown target slot')
        origin_command, linked_slot_id=original
        state=self.saga.provider.event_state(origin_command.calendar_id,origin_command.event_id)
        mirrored=self.saga.mirror(self.clinic,origin_command.calendar_id,origin_command.event_id)
        revision=self.saga.provider.revision(origin_command.calendar_id)
        with agenda.lock:
            assert_running_in_transaction(agenda)
            prior=self._row(agenda,request_id)
            if prior:
                if prior[0] != offer_id or prior[4] != to_slot:
                    raise AdvanceRejected('Request identity reused')
                if _authorize is not None:
                    _authorize(agenda, replay=True)
                return self._progress(request_id,prior)
            if inspect_agenda(agenda)['issues']:
                raise AdvanceRejected('Local agenda needs integrity review')
            offer=agenda.offers.get(offer_id)
            if (offer is None or offer.status!='pending' or now>=offer.expires_at
                    or to_slot not in offer.option_ids):
                raise AdvanceRejected('Valid unexpired advancement offer required')
            if not automatic_menu_allowed(agenda.lock.db, self.clinic,
                                          initiator=offer.initiator, option_ids=offer.option_ids):
                raise AdvanceRejected('Automatic offer violates strict single-slot policy')
            booking=agenda.bookings.get(offer.original_booking_id)
            if (not booking or booking.status!='confirmed' or
                booking.slot_id!=offer.original_slot_id or booking.slot_id!=linked_slot_id or
                booking.patient_token!=offer.patient_token):
                raise AdvanceRejected('Original booking changed')
            previous=agenda.slots[booking.slot_id]
            target=agenda.slots.get(to_slot)
            if (not target or target != offer.slot_snapshots.get(to_slot)
                    or target.start == previous.start or
                    (target.start > previous.start and offer.initiator != 'patient') or
                    target.professional_id!=previous.professional_id or
                    target.unit_id!=previous.unit_id or
                    target.service_id!=previous.service_id):
                raise AdvanceRejected('Same provider/unit/service required; postponement requires patient request')
            profile=agenda.patients.get(offer.patient_token)
            if not profile or not profile.contact_authorized:
                raise AdvanceRejected('Patient lacks contact authorization')
            if not to_slot in {s.slot_id for s in agenda._eligible_slots(
                    offer.patient_token, now=now, initiator=offer.initiator)}:
                raise AdvanceRejected('Target unavailable')
            lineage=agenda.lock.db.execute('''SELECT depth FROM cascade_offer_lineage
                WHERE clinic_id=? AND offer_id=?''',(self.clinic,offer_id)).fetchone()
            if (offer.initiator == 'nexus' and lineage
                    and lineage[0] >= self.cascade.max_depth):
                raise AdvanceRejected('Automatic cascade budget exhausted')
            if agenda.lock.db.execute('''SELECT 1 FROM advance_bridge WHERE
                clinic_id=? AND (offer_id=? OR (booking_id=? AND status IN
                ('pending_external','review_required'))) LIMIT 1''',
                (self.clinic,offer_id,booking.booking_id)).fetchone():
                raise AdvanceRejected('Offer or booking has another operation')
            # No simultaneous protected new booking on this patient.
            if agenda.lock.db.execute('''SELECT 1 FROM booking_bridge WHERE
                clinic_id=? AND patient_token=? AND status IN
                ('requested','pending_external','review_required') LIMIT 1''',
                (self.clinic,booking.patient_token)).fetchone():
                raise AdvanceRejected('Patient has unfinished new-booking operation')
            service=agenda.services[booking.service_id]
            original_end=previous.start+timedelta(minutes=service.duration_minutes)
            if (not state or not mirrored or state!=mirrored or not mirrored[5]
                or mirrored[0]!=previous.professional_id or mirrored[1]!=previous.unit_id
                or datetime.fromisoformat(mirrored[2])!=previous.start
                or datetime.fromisoformat(mirrored[3])!=original_end):
                raise AdvanceRejected('External event diverged from verified original')
            # Re-read any prior advance binding inside the local transaction.
            current_origin=self._origin_command(agenda,booking.booking_id)
            if current_origin != original:
                raise AdvanceRejected('Linked original changed during request')
            if _authorize is not None:
                _authorize(agenda, replay=False)
            command=SagaCommand(self.clinic,request_id,'move',origin_command.calendar_id,
                                origin_command.event_id,previous.professional_id,
                                previous.unit_id,target.start,
                                target.start+timedelta(minutes=service.duration_minutes),
                                revision,mirrored[4])
            hold_id='advance-'+hashlib.sha256((self.clinic+'\0'+request_id).encode()).hexdigest()[:48]
            agenda.internal_holds[hold_id]=Appointment(
                hold_id,booking.patient_token,target.professional_id,target.unit_id,
                command.start,command.end,target.resource_ids,
                service.buffer_before_minutes,service.buffer_after_minutes)
            offer.status='awaiting_external'
            agenda.lock.db.execute('''INSERT INTO advance_bridge VALUES
                (?,?,?,?,?,?,?,?,?, 'pending_external',NULL)''',
                (self.clinic,request_id,offer_id,booking.booking_id,
                 booking.patient_token,booking.slot_id,to_slot,
                 self.saga._serialize(command),now.isoformat()))
        return self.status(request_id)

    def _review(self, request_id,reason):
        agenda=self._agenda()
        with agenda.lock:
            agenda.lock.db.execute('''UPDATE advance_bridge SET
                status='review_required',reason=? WHERE clinic_id=? AND request_id=?
                AND status='pending_external' ''',(reason,self.clinic,request_id))
        return self.status(request_id)

    def process(self, request_id, *, interrupt_at=None):
        BookingBridge._identifier(request_id)
        if interrupt_at not in (None,'before_external','after_external',
                                'after_receipt','before_local_commit','after_saga'):
            raise ValueError('Invalid simulated interruption point')
        agenda=self._agenda()
        with agenda.lock:
            assert_running_in_transaction(agenda)
            row=self._row(agenda,request_id)
        if row is None:
            raise LookupError('Advance request missing')
        if row[7]!='pending_external':
            return self.status(request_id)
        with agenda.lock:
            offer=agenda.offers.get(row[0])
            lineage=agenda.lock.db.execute('''SELECT depth FROM cascade_offer_lineage
                WHERE clinic_id=? AND offer_id=?''',(self.clinic,row[0])).fetchone()
            policy_blocked = offer and offer.initiator == 'nexus' and (
                    agenda._already_advanced(row[1]) or
                    (lineage and lineage[0] >= self.cascade.max_depth))
            menu_blocked = (offer is not None and not automatic_menu_allowed(
                agenda.lock.db, self.clinic,
                initiator=offer.initiator, option_ids=offer.option_ids))
        if menu_blocked:
            return self._review(request_id,'SINGLE_SLOT_POLICY_REVIEW_REQUIRED')
        if policy_blocked:
            return self._review(request_id,'AUTOMATIC_POLICY_REVIEW_REQUIRED')
        command=self.saga._deserialize(row[5])
        if command.request_id!=request_id or command.clinic_id!=self.clinic or command.operation!='move':
            return self._review(request_id,'COMMAND_IDENTITY_MISMATCH')
        progress=self.saga.submit(command,interrupt_at=None if interrupt_at=='after_saga' else interrupt_at)
        if progress.status=='review_required':
            return self._review(request_id,'EXTERNAL_REVIEW_REQUIRED')
        if progress.status!='committed':
            return self.status(request_id)
        if interrupt_at=='after_saga':
            raise BridgeInterruption('Simulated crash after external move and before local confirmation')
        mirror=self.saga.mirror(self.clinic,command.calendar_id,command.event_id)
        state=self.saga.provider.event_state(command.calendar_id,command.event_id)
        try:
            with agenda.lock:
                assert_running_in_transaction(agenda)
                row=self._row(agenda,request_id)
                if row[7]!='pending_external':
                    return self._progress(request_id,row)
                offer_id,booking_id,patient,old_slot,target_slot,_,accepted_at,_,_=row
                booking=agenda.bookings.get(booking_id)
                offer=agenda.offers.get(offer_id)
                slot=agenda.slots.get(target_slot)
                old=agenda.slots.get(old_slot)
                lineage=agenda.lock.db.execute('''SELECT depth FROM cascade_offer_lineage
                    WHERE clinic_id=? AND offer_id=?''',(self.clinic,offer_id)).fetchone()
                if offer and not automatic_menu_allowed(
                        agenda.lock.db, self.clinic,
                        initiator=offer.initiator, option_ids=offer.option_ids):
                    raise _UnsafeFinalize('SINGLE_SLOT_POLICY_REVIEW_REQUIRED')
                if offer and offer.initiator == 'nexus' and (
                        agenda._already_advanced(booking_id) or
                        (lineage and lineage[0] >= self.cascade.max_depth)):
                    raise _UnsafeFinalize('AUTOMATIC_POLICY_REVIEW_REQUIRED')
                hold_id='advance-'+hashlib.sha256((self.clinic+'\0'+request_id).encode()).hexdigest()[:48]
                hold=agenda.internal_holds.get(hold_id)
                if (not mirror or not state or mirror!=state or not mirror[5]
                    or mirror[:4]!=(command.professional_id,command.unit_id,
                                    command.start.isoformat(),command.end.isoformat())
                    or not booking or booking.status!='confirmed' or booking.slot_id!=old_slot
                    or booking.patient_token!=patient or not offer
                    or offer.status!='awaiting_external' or offer.original_booking_id!=booking_id
                    or offer.original_slot_id!=old_slot or not slot or not old
                    or offer.slot_snapshots.get(target_slot)!=slot or
                    not hold or hold.patient_token!=patient
                    or hold.start!=command.start or hold.end!=command.end):
                    raise _UnsafeFinalize('MOVE_MIRROR_DIVERGED')
                # Local move + vacancy event share *one* SQLite transaction.
                # If this local transaction fails, both old booking and hold survive.
                agenda.internal_holds.pop(hold_id)
                offer.status='pending'
                decision=agenda.respond(offer_id,target_slot,now=datetime.fromisoformat(accepted_at))
                if decision.status!='confirmed' or decision.booking_id!=booking_id or decision.freed_slot_id!=old_slot:
                    raise _UnsafeFinalize('LOCAL_ADVANCE_REJECTED')
                queue=CascadeEngine.attach_existing_transaction(
                    agenda, max_depth=self.cascade.max_depth)
                parent=agenda.lock.db.execute('''SELECT depth FROM cascade_offer_lineage
                    WHERE clinic_id=? AND offer_id=?''',(self.clinic,offer_id)).fetchone()
                depth=((parent[0] if parent else 0)+1 if offer.initiator=='nexus' else 0)
                queue._enqueue(old_slot,'protected-move:'+request_id,
                               now=datetime.fromisoformat(accepted_at),depth=depth)
                queue._reconcile(datetime.fromisoformat(accepted_at))
                agenda.lock.db.execute('''UPDATE advance_bridge SET status='confirmed'
                    WHERE clinic_id=? AND request_id=? AND status='pending_external' ''',
                    (self.clinic,request_id))
                return AdvanceProgress(request_id,'confirmed',booking_id,old_slot)
        except _UnsafeFinalize as exc:
            return self._review(request_id,str(exc))

    def submit(self,offer_id,to_slot,request_id,*,now,interrupt_at=None):
        self.stage(offer_id,to_slot,request_id,now=now)
        return self.process(request_id,interrupt_at=interrupt_at)

    def recover(self,*,limit=100):
        if type(limit) is not int or not 1<=limit<=1000:
            raise ValueError('Invalid recovery batch')
        agenda=self._agenda()
        with agenda.lock:
            ids=[r[0] for r in agenda.lock.db.execute('''SELECT request_id FROM
                advance_bridge WHERE clinic_id=? AND status='pending_external'
                ORDER BY rowid LIMIT ?''',(self.clinic,limit)).fetchall()]
        results=[]
        for request_id in ids:
            try:
                results.append(self.process(request_id))
            except (OSError,sqlite3.Error,TimeoutError):
                results.append(self.status(request_id))
        return tuple(results)
