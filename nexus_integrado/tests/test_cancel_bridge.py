"""Isolated offline cancellation, concurrency, restart, drift and regression checks."""
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from nexus_adaptacao.advance_bridge import AdvanceBridge
from nexus_adaptacao.booking_bridge import BookingBridge,BridgeInterruption
from nexus_adaptacao.calendar_saga import CalendarSaga,SimulatedInterruption
from nexus_adaptacao.cancel_bridge import CancelBridge,CancelRejected
from nexus_adaptacao.durable_agenda import DurableAgenda
from nexus_adaptacao.integrity import inspect_agenda
from nexus_adaptacao.mock_calendar_writer import SQLiteMockCalendar
from nexus_adaptacao.rules import Practitioner,ServiceProfile,Slot
from nexus_adaptacao.workflow import ClientPreference,SimulatedAgenda
from nexus_adaptacao.cascade import CascadeEngine

TZ=ZoneInfo('America/Sao_Paulo')
NOW=datetime(2026,10,20,8,tzinfo=TZ)
START=datetime(2026,10,23,10,tzinfo=TZ)


def fixture():
    services=[ServiceProfile('svc','physiotherapy',60)]
    professionals=[Practitioner('dr',frozenset({'physiotherapy'}))]
    slots=[Slot(f's{x}','svc','dr','unit',START+timedelta(hours=x),
                START+timedelta(hours=x+1)) for x in range(5)]
    patients=[ClientPreference(f'p{x}','svc',True,waiting_for_new_appointment=True)
              for x in range(5)]
    return SimulatedAgenda(services,professionals,slots,patients)


class ProtectedCancellationTests(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup)
        root=Path(t.name)
        self.path=root/'agenda.sqlite';self.saga_path=root/'saga.sqlite'
        self.external=root/'external.sqlite'
        self.provider=SQLiteMockCalendar(self.external)
        self.saga=CalendarSaga(self.saga_path,self.provider)
        self.agenda=DurableAgenda.create(self.path,'clinic',fixture())
        self.booking=BookingBridge(self.path,'clinic',self.saga)
        self.cancel=CancelBridge(self.path,'clinic',self.saga)
        offer=self.agenda.create_offer('p0',now=NOW)
        progress=self.booking.submit(offer.offer_id,'s2','original',now=NOW)
        self.booking_id=progress.booking_id
        self.assertEqual(progress.status,'confirmed')

    def reboot(self):
        self.provider=SQLiteMockCalendar(self.external)
        self.saga=CalendarSaga(self.saga_path,self.provider)
        self.cancel=CancelBridge(self.path,'clinic',self.saga)

    def local(self):
        return DurableAgenda.open(self.path,'clinic')

    def event(self):
        with self.agenda.lock:
            cmd=self.saga._deserialize(self.agenda.lock.db.execute('''SELECT command_json FROM
               booking_bridge WHERE clinic_id='clinic' AND request_id='original' ''').fetchone()[0])
        return cmd.calendar_id,cmd.event_id

    def stage(self,request='cancel-1'):
        return self.cancel.stage(self.booking_id,request,now=NOW)

    def test_01_stage_does_not_cancel_externally(self):
        self.assertEqual(self.stage().status,'pending_external')
        self.assertEqual(self.local().bookings[self.booking_id].status,'pending_cancel')
        self.assertEqual(self.provider.revision(self.event()[0]),1)

    def test_02_stage_does_not_release_cascade(self):
        self.stage()
        with self.agenda.lock:
            self.assertEqual(self.agenda.lock.db.execute('SELECT COUNT(*) FROM cascade_events').fetchone()[0],0)
        self.assertNotIn('s2',[s.slot_id for s in self.local().available_for('p1',now=NOW)])

    def test_03_cancel_applies_once_and_releases_vacancy(self):
        p=self.cancel.submit(self.booking_id,'cancel-1',now=NOW)
        self.assertEqual((p.status,p.freed_slot_id),('confirmed','s2'))
        self.assertEqual(self.local().bookings[self.booking_id].status,'cancelled')
        cal,event=self.event()
        self.assertEqual(self.provider.event_state(cal,event)[5],0)
        self.assertEqual(self.provider.revision(cal),2)
        with self.agenda.lock:
            self.assertEqual(self.agenda.lock.db.execute('SELECT COUNT(*) FROM cascade_events').fetchone()[0],1)

    def test_04_cascade_prepares_only_after_commit(self):
        self.stage()
        self.assertEqual(CascadeEngine(self.local(),refresh=lambda now:None).tick(now=NOW).newly_prepared,())
        self.cancel.process('cancel-1')
        prepared=CascadeEngine(self.local(),refresh=lambda now:None).tick(now=NOW).newly_prepared
        self.assertTrue(any('s2' in p.option_ids for p in prepared))

    def test_05_idempotent_replay(self):
        self.cancel.submit(self.booking_id,'cancel-1',now=NOW)
        a=self.cancel.process('cancel-1')
        b=self.cancel.stage(self.booking_id,'cancel-1',now=NOW)
        self.assertEqual(a,b)
        self.assertEqual(self.provider.revision(self.event()[0]),2)

    def test_06_crash_before_external(self):
        self.stage()
        with self.assertRaises(SimulatedInterruption):self.cancel.process('cancel-1',interrupt_at='before_external')
        self.assertEqual(self.local().bookings[self.booking_id].status,'pending_cancel')
        self.reboot()
        self.assertEqual(self.cancel.recover()[0].status,'confirmed')

    def test_07_crash_after_external(self):
        self.stage()
        with self.assertRaises(SimulatedInterruption):self.cancel.process('cancel-1',interrupt_at='after_external')
        self.assertEqual(self.local().bookings[self.booking_id].status,'pending_cancel')
        self.reboot()
        self.assertEqual(self.cancel.recover()[0].status,'confirmed')
        self.assertEqual(self.provider.revision(self.event()[0]),2)

    def test_08_crash_after_receipt(self):
        self.stage()
        with self.assertRaises(SimulatedInterruption):self.cancel.process('cancel-1',interrupt_at='after_receipt')
        self.reboot()
        self.assertEqual(self.cancel.recover()[0].status,'confirmed')

    def test_09_crash_after_saga(self):
        self.stage()
        with self.assertRaises(BridgeInterruption):self.cancel.process('cancel-1',interrupt_at='after_saga')
        self.reboot()
        self.assertEqual(self.cancel.recover()[0].status,'confirmed')

    def test_10_competing_request_same_booking_rejected(self):
        self.stage()
        with self.assertRaises(CancelRejected):self.stage('other-cancel')

    def test_11_request_id_reused_other_booking(self):
        self.stage()
        with self.assertRaises(CancelRejected):self.cancel.stage('unknown','cancel-1',now=NOW)

    def test_12_reject_unbound_appointment(self):
        with self.agenda.lock:
            from nexus_adaptacao.workflow import Booking
            self.agenda.bookings['unbound']=Booking('unbound','p1','svc','s4')
        with self.assertRaises(CancelRejected):self.cancel.stage('unbound','req-unbound',now=NOW)

    def test_13_external_drift_before_stage_rejected(self):
        cal,ev=self.event()
        self.provider.change(operation='move',calendar_id=cal,event_id=ev,
            professional_id='dr',unit_id='unit',start=START+timedelta(hours=3),
            end=START+timedelta(hours=4),idempotency_key='outside',
            expected_revision=1,expected_event_version=1)
        with self.assertRaises(CancelRejected):self.stage()

    def test_14_calendar_revision_conflict_needs_review(self):
        self.stage()
        cal,ev=self.event()
        self.provider.change(operation='create',calendar_id=cal,event_id='unrelated',
            professional_id='dr',unit_id='unit',start=START+timedelta(hours=9),
            end=START+timedelta(hours=10),idempotency_key='new',expected_revision=1)
        p=self.cancel.process('cancel-1')
        self.assertEqual(p.status,'review_required')
        self.assertEqual(self.local().bookings[self.booking_id].status,'pending_cancel')

    def test_15_unexpected_external_change_after_commit(self):
        self.stage()
        with self.assertRaises(BridgeInterruption):self.cancel.process('cancel-1',interrupt_at='after_saga')
        cal,ev=self.event()
        # External state is now inactive. Unexpected reactivation by a third party
        # is simulated directly; local cancellation must not complete.
        from sqlite3 import connect
        with connect(self.external) as db:
            db.execute('UPDATE mock_events SET active=1 WHERE calendar_id=? AND event_id=?',(cal,ev))
        self.assertEqual(self.cancel.process('cancel-1').status,'review_required')
        self.assertEqual(self.local().bookings[self.booking_id].status,'pending_cancel')

    def test_16_rollback_when_local_state_changes(self):
        self.stage()
        with self.agenda.lock:
            from dataclasses import replace
            self.agenda.bookings[self.booking_id]=replace(self.agenda.bookings[self.booking_id],slot_id='s4')
        self.assertEqual(self.cancel.process('cancel-1').status,'review_required')
        self.assertEqual(self.local().bookings[self.booking_id].status,'pending_cancel')

    def test_17_no_cascade_on_review(self):
        self.stage()
        with self.agenda.lock:
            from dataclasses import replace
            self.agenda.bookings[self.booking_id]=replace(self.agenda.bookings[self.booking_id],slot_id='s4')
        self.cancel.process('cancel-1')
        with self.agenda.lock:
            self.assertEqual(self.agenda.lock.db.execute('SELECT COUNT(*) FROM cascade_events').fetchone()[0],0)

    def test_18_same_booking_in_other_clinic_isolated(self):
        DurableAgenda.create(self.path,'other',fixture())
        other=CancelBridge(self.path,'other',self.saga)
        with self.assertRaises(LookupError):other.status('cancel-1')
        self.assertEqual(other.recover(),())

    def test_19_concurrent_retry_is_idempotent(self):
        self.stage()
        with ThreadPoolExecutor(max_workers=5) as pool:
            p=list(pool.map(lambda _:self.cancel.process('cancel-1'),range(5)))
        self.assertTrue(all(x.status=='confirmed' for x in p))
        self.assertEqual(self.provider.revision(self.event()[0]),2)

    def test_20_cannot_cancel_after_cancel(self):
        self.cancel.submit(self.booking_id,'cancel-1',now=NOW)
        with self.assertRaises(CancelRejected):self.stage('cancel-2')

    def test_21_recover_skips_confirmed(self):
        self.cancel.submit(self.booking_id,'cancel-1',now=NOW)
        self.assertEqual(self.cancel.recover(),())

    def test_22_review_not_auto_recovered(self):
        self.stage()
        cal,_=self.event()
        self.provider.change(operation='create',calendar_id=cal,event_id='other',
            professional_id='dr',unit_id='unit',start=START+timedelta(hours=9),
            end=START+timedelta(hours=10),idempotency_key='other',expected_revision=1)
        self.cancel.process('cancel-1')
        self.reboot()
        self.assertEqual(self.cancel.recover(),())
        self.assertEqual(self.cancel.status('cancel-1').status,'review_required')

    def test_23_integrity_after_cancel(self):
        self.cancel.submit(self.booking_id,'cancel-1',now=NOW)
        self.assertEqual(inspect_agenda(self.local())['issues'],{})

    def test_24_bad_request_identifiers_rejected(self):
        for ident in ('', ' '*3,'x'*129,13):
            with self.subTest(ident=ident):
                with self.assertRaises(CancelRejected):self.cancel.stage(self.booking_id,ident,now=NOW)

    def test_25_recover_limit_validation(self):
        with self.assertRaises(ValueError):self.cancel.recover(limit=0)
        with self.assertRaises(ValueError):self.cancel.recover(limit=True)

    def test_26_cancel_after_protected_advance(self):
        advance=AdvanceBridge(self.path,'clinic',self.saga)
        offer=self.agenda.create_offer('p0',now=NOW)
        self.assertEqual(advance.submit(offer.offer_id,'s0','move-0',now=NOW).status,'confirmed')
        p=self.cancel.submit(self.booking_id,'cancel-1',now=NOW)
        self.assertEqual(p.freed_slot_id,'s0')
        self.assertEqual(self.provider.revision(self.event()[0]),3)

    def test_27_pending_advance_prevents_cancel(self):
        advance=AdvanceBridge(self.path,'clinic',self.saga)
        offer=self.agenda.create_offer('p0',now=NOW)
        advance.stage(offer.offer_id,'s0','advance-pending',now=NOW)
        with self.assertRaises(CancelRejected):self.stage()


if __name__=='__main__':unittest.main()

class CancellationServiceTests(unittest.TestCase):
    setUp=ProtectedCancellationTests.setUp
    stage=ProtectedCancellationTests.stage
    local=ProtectedCancellationTests.local
    event=ProtectedCancellationTests.event
    reboot=ProtectedCancellationTests.reboot
    """Dedicated service boundary tests using the same fixture."""
    def identity(self,clinic='clinic',role='operator'):
        from nexus_adaptacao.access import AccessIdentity
        return AccessIdentity(clinic,role,'fake',NOW+timedelta(hours=1))

    def service(self,enabled=True):
        from nexus_adaptacao.scheduling_service import SchedulingService
        return SchedulingService(self.path,lambda *args:None,
                                 cancel_bridge=self.cancel if enabled else None)

    def test_28_opt_in_required(self):
        with self.assertRaises(ValueError):
            self.service(False).execute(self.identity(),'cancel_reserve',
                {'booking_id':self.booking_id,'request_id':'req'},now=NOW)

    def test_29_authorized_stages(self):
        out=self.service().execute(self.identity(),'cancel_reserve',
                {'booking_id':self.booking_id,'request_id':'req'},now=NOW)
        self.assertEqual(out['status'],'pending_external')
        self.assertFalse(out['google_written'])

    def test_30_authorized_finishes(self):
        self.stage()
        out=self.service().execute(self.identity(),'cancel_finish',{'request_id':'cancel-1'},now=NOW)
        self.assertEqual(out['status'],'confirmed')

    def test_31_authorized_status(self):
        self.stage()
        self.assertEqual(self.service().execute(self.identity(),'cancel_status',
            {'request_id':'cancel-1'},now=NOW)['status'],'pending_external')

    def test_32_authorized_recovery(self):
        self.stage()
        out=self.service().execute(self.identity(),'cancel_recover',{},now=NOW)
        self.assertEqual(out['requests'][0]['status'],'confirmed')

    def test_33_viewer_blocked(self):
        with self.assertRaises(PermissionError):
            self.service().execute(self.identity(role='viewer'),'cancel_recover',{},now=NOW)

    def test_34_other_clinic_blocked(self):
        with self.assertRaises(PermissionError):
            self.service().execute(self.identity(clinic='other'),'cancel_recover',{},now=NOW)

    def test_35_fields_strict(self):
        with self.assertRaises(ValueError):
            self.service().execute(self.identity(),'cancel_reserve',
                {'booking_id':self.booking_id,'request_id':'req','injected':'x'},now=NOW)

    def test_36_old_local_cancel_blocked_when_protected(self):
        with self.assertRaises(ValueError):
            self.service().execute(self.identity(),'cancel',{'booking_id':self.booking_id},now=NOW)

    def test_37_old_local_click_blocked_when_protected(self):
        with self.assertRaises(ValueError):
            self.service().execute(self.identity(),'click',
                {'patient':'p1','offer_id':'fake','option_id':'s0'},now=NOW)

    def test_38_pending_local_cancel_missing_request_detected(self):
        from dataclasses import replace
        with self.agenda.lock:
            booking=self.agenda.bookings[self.booking_id]
            self.agenda.bookings[self.booking_id]=replace(booking,status='pending_cancel')
        self.assertIn('cancel_pending_without_request',inspect_agenda(self.local())['issues'])

    def test_39_cancel_request_missing_booking_detected(self):
        self.stage()
        with self.agenda.lock:
            del self.agenda.bookings[self.booking_id]
        self.assertIn('cancel_pending_booking_missing_or_changed',inspect_agenda(self.local())['issues'])

    def test_40_confirmed_cancel_change_detected(self):
        self.cancel.submit(self.booking_id,'cancel-1',now=NOW)
        from dataclasses import replace
        with self.agenda.lock:
            current=self.agenda.bookings[self.booking_id]
            self.agenda.bookings[self.booking_id]=replace(current,status='confirmed')
        self.assertIn('cancel_confirmed_booking_inconsistent',inspect_agenda(self.local())['issues'])

    def test_42_local_commit_failure_rolls_back_vacancy_and_booking(self):
        from unittest.mock import patch
        import sqlite3
        self.stage()
        with patch.object(CascadeEngine,'_enqueue',side_effect=sqlite3.OperationalError('simulated')):
            with self.assertRaises(sqlite3.OperationalError):
                self.cancel.process('cancel-1')
        self.assertEqual(self.local().bookings[self.booking_id].status,'pending_cancel')
        self.assertEqual(self.cancel.status('cancel-1').status,'pending_external')
        with self.agenda.lock:
            self.assertEqual(self.agenda.lock.db.execute('SELECT COUNT(*) FROM cascade_events').fetchone()[0],0)
        self.reboot()
        self.assertEqual(self.cancel.recover()[0].status,'confirmed')
        self.assertEqual(self.provider.revision(self.event()[0]),2)

    def test_43_pending_cancel_is_not_eligible_for_new_poll(self):
        self.stage()
        self.assertEqual(self.local().available_for('p0',now=NOW),())

    def test_44_saga_identity_conflict_requires_review(self):
        from nexus_adaptacao.calendar_saga import SagaCommand
        self.stage()
        with self.agenda.lock:
            raw=self.agenda.lock.db.execute("SELECT command_json FROM cancel_bridge WHERE clinic_id='clinic' AND request_id='cancel-1'").fetchone()[0]
        cmd=self.saga._deserialize(raw)
        wrong=SagaCommand(self.cancel.clinic,'cancel-1','move',cmd.calendar_id,cmd.event_id,
                 cmd.professional_id,cmd.unit_id,START,START+timedelta(hours=1),
                 cmd.expected_revision,cmd.expected_event_version)
        self.saga.prepare(wrong)
        self.assertEqual(self.cancel.process('cancel-1').status,'review_required')
        self.assertEqual(self.local().bookings[self.booking_id].status,'pending_cancel')

    def test_41_no_patient_data_in_integrity(self):
        self.stage()
        result=inspect_agenda(self.local())
        self.assertEqual(result['cancellation_requests'],1)
        self.assertNotIn('p0',str(result))
