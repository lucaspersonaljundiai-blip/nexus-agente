"""Mock-only, durable, *protected cancellation* of an existing linked booking.

A cancellation does not free a vacancy until the mock calendar has committed
and the local booking and cascade event have been updated in one SQLite commit.
Ambiguous external results remain pending/review_required and do not trigger
outbound offers. This is NOT an adapter for Google Calendar or real patients.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
import sqlite3

from .advance_bridge import AdvanceBridge, AdvanceRejected
from .booking_bridge import BookingBridge, BridgeRejected, BridgeInterruption
from .calendar_saga import CalendarSaga, SagaCommand, SagaRejected
from .cascade import CascadeEngine
from .durable_agenda import DurableAgenda
from .integrity import inspect_agenda
from .operational_safety import assert_running_in_transaction
from .rules import _ensure_aware


class CancelRejected(BridgeRejected):
    pass


class _UnsafeCancel(Exception):
    pass


@dataclass(frozen=True)
class CancelProgress:
    request_id: str
    status: str  # pending_external / confirmed / review_required
    booking_id: str | None = None
    freed_slot_id: str | None = None
    reason: str | None = None
    demo_only: bool = True
    google_written: bool = False
    messages_sent: int = 0


class CancelBridge:
    """Tenant-scoped cancellation; mock provider only, disabled unless opted in."""

    def __init__(self, agenda_path, clinic_id: str, saga: CalendarSaga):
        if type(saga) is not CalendarSaga:
            raise CancelRejected('Only local simulated CalendarSaga supported')
        self.advances = AdvanceBridge(agenda_path, clinic_id, saga)
        self.clinic = self.advances.clinic
        self.path = self.advances.path
        self.saga = saga
        agenda = self._agenda()
        with agenda.lock:
            agenda.lock.db.execute('''CREATE TABLE IF NOT EXISTS cancel_bridge (
                clinic_id TEXT NOT NULL, request_id TEXT NOT NULL,
                booking_id TEXT NOT NULL, patient_token TEXT NOT NULL,
                slot_id TEXT NOT NULL, command_json TEXT NOT NULL,
                requested_at TEXT NOT NULL,
                status TEXT NOT NULL CHECK(status IN
                    ('pending_external','confirmed','review_required')),
                reason TEXT,
                PRIMARY KEY(clinic_id,request_id), UNIQUE(clinic_id,booking_id))''')

    @staticmethod
    def _identifier(value):
        try:
            return BookingBridge._identifier(value)
        except BridgeRejected as exc:
            raise CancelRejected(str(exc)) from exc

    def _agenda(self):
        return DurableAgenda.open(self.path,self.clinic)

    def _row(self,agenda,request_id):
        return agenda.lock.db.execute('''SELECT booking_id,patient_token,slot_id,
            command_json,requested_at,status,reason FROM cancel_bridge
            WHERE clinic_id=? AND request_id=?''', (self.clinic,request_id)).fetchone()

    @staticmethod
    def _progress(request_id,row):
        status=row[5]
        return CancelProgress(request_id,status,row[0] if status=='confirmed' else None,
                              row[2] if status=='confirmed' else None,row[6])

    def status(self,request_id):
        self._identifier(request_id)
        agenda=self._agenda()
        with agenda.lock:
            row=self._row(agenda,request_id)
        if row is None:
            raise LookupError('Cancellation not found in selected clinic')
        return self._progress(request_id,row)

    def stage(self, booking_id, request_id, *, now: datetime, _authorize=None):
        # Internal host guard; its durable claim rolls back with local staging.
        self._identifier(booking_id)
        self._identifier(request_id)
        _ensure_aware(now)
        agenda=self._agenda()
        with agenda.lock:
            assert_running_in_transaction(agenda)
            prior=self._row(agenda,request_id)
            if prior:
                if prior[0]!=booking_id:
                    raise CancelRejected('Immutable request reused for another booking')
                if _authorize is not None:
                    _authorize(agenda, replay=True)
                return self._progress(request_id,prior)
            booking=agenda.bookings.get(booking_id)
            if not booking or booking.status!='confirmed':
                raise CancelRejected('Only confirmed linked bookings can be cancelled')
            try:
                origin,linked_slot=self.advances._origin_command(agenda,booking_id)
            except AdvanceRejected as exc:
                raise CancelRejected(str(exc)) from exc
            if booking.slot_id!=linked_slot:
                raise CancelRejected('Original booking differs from verified event')
            slot=agenda.slots.get(linked_slot)
            if not slot:
                raise CancelRejected('Unknown original slot')
            service=agenda.services[booking.service_id]
        # Read the separate provider and saga journals OUTSIDE local SQLite lock.
        try:
            self.saga.status(self.clinic,request_id)
        except LookupError:
            pass
        else:
            raise CancelRejected('Request identity already used by external journal')
        mirror=self.saga.mirror(self.clinic,origin.calendar_id,origin.event_id)
        external=self.saga.provider.event_state(origin.calendar_id,origin.event_id)
        revision=self.saga.provider.revision(origin.calendar_id)
        with agenda.lock:
            assert_running_in_transaction(agenda)
            prior=self._row(agenda,request_id)
            if prior:
                if prior[0]!=booking_id:
                    raise CancelRejected('Immutable request reused')
                if _authorize is not None:
                    _authorize(agenda, replay=True)
                return self._progress(request_id,prior)
            if inspect_agenda(agenda)['issues']:
                raise CancelRejected('Local integrity check failed')
            booking=agenda.bookings.get(booking_id)
            slot=agenda.slots.get(linked_slot)
            if (not booking or booking.status!='confirmed' or
                booking.slot_id!=linked_slot or not slot or
                self.advances._origin_command(agenda,booking_id)!=(origin,linked_slot)):
                raise CancelRejected('Original appointment changed')
            if agenda.lock.db.execute('''SELECT 1 FROM advance_bridge WHERE clinic_id=?
                AND booking_id=? AND status IN ('pending_external','review_required') LIMIT 1''',
                (self.clinic,booking_id)).fetchone():
                raise CancelRejected('Advancement pending or under review')
            if agenda.lock.db.execute('''SELECT 1 FROM booking_bridge WHERE clinic_id=?
                AND patient_token=? AND status IN ('requested','pending_external',
                'review_required') LIMIT 1''',(self.clinic,booking.patient_token)).fetchone():
                raise CancelRejected('Another patient operation is not resolved')
            expected_end=slot.start+timedelta(minutes=service.duration_minutes)
            if (not mirror or not external or mirror!=external or not mirror[5]
                or mirror[:4]!=(slot.professional_id,slot.unit_id,
                                 slot.start.isoformat(),expected_end.isoformat())):
                raise CancelRejected('Externally linked calendar event diverged')
            cmd=SagaCommand(self.clinic,request_id,'cancel',origin.calendar_id,
                origin.event_id,slot.professional_id,slot.unit_id,
                slot.start,expected_end,revision,mirror[4])
            if _authorize is not None:
                _authorize(agenda, replay=False)
            agenda.mark_cancel_pending(booking_id,now=now)
            agenda.lock.db.execute('''INSERT INTO cancel_bridge VALUES
                (?,?,?,?,?,?,?,'pending_external',NULL)''',
                (self.clinic,request_id,booking_id,booking.patient_token,
                 linked_slot,self.saga._serialize(cmd),now.isoformat()))
        return self.status(request_id)

    def _review(self,request_id,reason):
        agenda=self._agenda()
        with agenda.lock:
            agenda.lock.db.execute('''UPDATE cancel_bridge SET
                status='review_required',reason=? WHERE clinic_id=? AND request_id=?
                AND status='pending_external' ''',(reason,self.clinic,request_id))
        return self.status(request_id)

    def process(self,request_id,*,interrupt_at=None):
        self._identifier(request_id)
        if interrupt_at not in (None,'before_external','after_external','after_receipt',
                                'before_local_commit','after_saga'):
            raise ValueError('Unknown interruption stage')
        agenda=self._agenda()
        with agenda.lock:
            assert_running_in_transaction(agenda)
            row=self._row(agenda,request_id)
        if not row:
            raise LookupError('Cancellation request unavailable')
        if row[5]!='pending_external':
            return self._progress(request_id,row)
        command=self.saga._deserialize(row[3])
        if (command.operation!='cancel' or command.request_id!=request_id or
            command.clinic_id!=self.clinic):
            return self._review(request_id,'COMMAND_IDENTITY_MISMATCH')
        try:
            result=self.saga.submit(command,interrupt_at=(None if interrupt_at=='after_saga' else interrupt_at))
        except SagaRejected:
            # Another worker claimed this calendar operation identity between
            # stage and process. Preserve the original booking for review.
            return self._review(request_id,'SAGA_IDENTITY_CONFLICT')
        if result.status=='review_required':
            return self._review(request_id,'EXTERNAL_REVIEW_REQUIRED')
        if result.status!='committed':
            return self.status(request_id)
        if interrupt_at=='after_saga':
            raise BridgeInterruption('Simulated crash after external cancellation')
        # Provider check is not a distributed atomic transaction. Drift later
        # still requires an external reconciler; never claim Google guarantees.
        mirror=self.saga.mirror(self.clinic,command.calendar_id,command.event_id)
        state=self.saga.provider.event_state(command.calendar_id,command.event_id)
        try:
            with agenda.lock:
                assert_running_in_transaction(agenda)
                row=self._row(agenda,request_id)
                if row[5]!='pending_external':
                    return self._progress(request_id,row)
                booking_id,patient,slot_id,_,requested_at,_,_=row
                booking=agenda.bookings.get(booking_id)
                slot=agenda.slots.get(slot_id)
                if (not mirror or not state or mirror!=state or mirror[5]!=0
                    or mirror[:4]!=(command.professional_id,command.unit_id,
                                    command.start.isoformat(),command.end.isoformat())
                    or not booking or booking.patient_token!=patient
                    or booking.slot_id!=slot_id or booking.status!='pending_cancel'
                    or not slot or slot.start!=command.start):
                    raise _UnsafeCancel('CANCEL_MIRROR_DIVERGED')
                timestamp=datetime.fromisoformat(requested_at)
                agenda.confirm_cancel(booking_id,now=timestamp)
                queue=CascadeEngine.attach_existing_transaction(agenda)
                queue._enqueue(slot_id,'protected-cancel:'+request_id,now=timestamp,depth=0)
                queue._reconcile(timestamp)
                agenda.lock.db.execute('''UPDATE cancel_bridge SET status='confirmed'
                    WHERE clinic_id=? AND request_id=? AND status='pending_external' ''',
                    (self.clinic,request_id))
                return CancelProgress(request_id,'confirmed',booking_id,slot_id)
        except _UnsafeCancel as exc:
            return self._review(request_id,str(exc))

    def submit(self,booking_id,request_id,*,now,interrupt_at=None):
        self.stage(booking_id,request_id,now=now)
        return self.process(request_id,interrupt_at=interrupt_at)

    def recover(self,*,limit=100):
        if type(limit) is not int or not 1<=limit<=1000:
            raise ValueError('Invalid recovery batch')
        agenda=self._agenda()
        with agenda.lock:
            ids=[r[0] for r in agenda.lock.db.execute('''SELECT request_id FROM cancel_bridge
                WHERE clinic_id=? AND status='pending_external' ORDER BY rowid LIMIT ?''',
                (self.clinic,limit)).fetchall()]
        results=[]
        for request_id in ids:
            try:
                results.append(self.process(request_id))
            except (OSError,sqlite3.Error,TimeoutError):
                results.append(self.status(request_id))
        return tuple(results)
