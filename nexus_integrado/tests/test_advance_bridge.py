"""No external services. Verify durable protected mock-calendar advances."""
import json
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from nexus_adaptacao.advance_bridge import AdvanceBridge, AdvanceRejected
from nexus_adaptacao.booking_bridge import BookingBridge, BridgeInterruption
from nexus_adaptacao.calendar_saga import CalendarSaga, SimulatedInterruption
from nexus_adaptacao.cascade import CascadeEngine
from nexus_adaptacao.durable_agenda import DurableAgenda
from nexus_adaptacao.integrity import inspect_agenda
from nexus_adaptacao.mock_calendar_writer import SQLiteMockCalendar
from nexus_adaptacao.rules import Practitioner, ServiceProfile, Slot
from nexus_adaptacao.workflow import ClientPreference, SimulatedAgenda, Booking

TZ=ZoneInfo('America/Sao_Paulo')
NOW=datetime(2026,10,20,8,tzinfo=TZ)
START=datetime(2026,10,22,10,tzinfo=TZ)


def fixture():
    service=ServiceProfile('svc','physiotherapy',60)
    prof=Practitioner('prof',frozenset({'physiotherapy'}))
    slots=[Slot(f's{i}','svc','prof','unit',START+timedelta(hours=i),
                START+timedelta(hours=i+1)) for i in range(4)]
    patients=[ClientPreference(f'p{i}','svc',True,waiting_for_new_appointment=True)
              for i in range(4)]
    return SimulatedAgenda([service],[prof],slots,patients)


class AdvanceBridgeTests(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup)
        root=Path(t.name)
        self.path=root/'agenda.sqlite';self.saga_path=root/'saga.sqlite'
        self.provider_path=root/'provider.sqlite'
        self.provider=SQLiteMockCalendar(self.provider_path)
        self.saga=CalendarSaga(self.saga_path,self.provider)
        self.agenda=DurableAgenda.create(self.path,'a',fixture())
        self.booking=BookingBridge(self.path,'a',self.saga)
        self.advance=AdvanceBridge(self.path,'a',self.saga)
        self.book_appointment('p0','s3','create-0')
        self.offer=self.agenda.create_offer('p0',now=NOW)
        self.assertIn('s0',self.offer.option_ids)

    def book_appointment(self,patient,slot,request):
        offer=self.agenda.create_offer(patient,now=NOW)
        return self.booking.submit(offer.offer_id,slot,request,now=NOW)

    def reboot(self):
        self.provider=SQLiteMockCalendar(self.provider_path)
        self.saga=CalendarSaga(self.saga_path,self.provider)
        self.booking=BookingBridge(self.path,'a',self.saga)
        self.advance=AdvanceBridge(self.path,'a',self.saga)

    def original(self):
        return next(b for b in DurableAgenda.open(self.path,'a').bookings.values()
                    if b.patient_token=='p0')

    def event(self):
        with self.agenda.lock:
            cmd=self.saga._deserialize(self.agenda.lock.db.execute('''SELECT command_json
              FROM booking_bridge WHERE clinic_id='a' AND request_id='create-0' ''').fetchone()[0])
        return cmd.calendar_id,cmd.event_id

    def stage(self,request='adv-1',target='s0'):
        return self.advance.stage(self.offer.offer_id,target,request,now=NOW)

    def test_01_stage_is_not_a_move(self):
        p=self.stage()
        self.assertEqual(p.status,'pending_external')
        self.assertIsNone(p.freed_slot_id)
        self.assertEqual(self.original().slot_id,'s3')
        self.assertEqual(self.provider.revision(self.event()[0]),1)

    def test_02_reserve_new_slot_not_old(self):
        self.stage()
        state=DurableAgenda.open(self.path,'a')
        self.assertEqual(self.original().slot_id,'s3')
        self.assertTrue(state.internal_holds)
        self.assertEqual([x.slot_id for x in state.available_for('p1',now=NOW)],['s1','s2'])

    def test_03_external_move_then_local_commit(self):
        p=self.advance.submit(self.offer.offer_id,'s0','adv-1',now=NOW)
        self.assertEqual(p.status,'confirmed')
        self.assertEqual((p.booking_id,p.freed_slot_id),(self.original().booking_id,'s3'))
        self.assertEqual(self.original().slot_id,'s0')
        self.assertEqual(self.provider.revision(self.event()[0]),2)
        self.assertEqual(len(self.provider.events(self.event()[0])),1)
        self.assertEqual(DurableAgenda.open(self.path,'a').internal_holds,{})
        self.assertEqual(inspect_agenda(self.agenda)['issues'],{})

    def test_04_cascade_freed_vacancy_is_journalled(self):
        self.advance.submit(self.offer.offer_id,'s0','adv-1',now=NOW)
        with self.agenda.lock:
            events=self.agenda.lock.db.execute('''SELECT event_key,slot_id FROM cascade_events
                WHERE clinic_id='a' ''').fetchall()
        self.assertEqual(events,[('protected-move:adv-1','s3')])

    def test_05_dispatch_only_after_commit(self):
        self.stage()
        self.assertEqual(self.advance.cascade.tick(now=NOW).newly_prepared,())
        self.advance.process('adv-1')
        tick=self.advance.cascade.tick(now=NOW)
        self.assertTrue(any(o.vacancy_slot_id=='s3' for o in tick.newly_prepared))
        self.assertEqual(self.original().slot_id,'s0')

    def test_06_duplicate_replay_no_new_event(self):
        a=self.advance.submit(self.offer.offer_id,'s0','adv-1',now=NOW)
        b=self.advance.process('adv-1')
        self.assertEqual(a,b)
        self.assertEqual(self.provider.revision(self.event()[0]),2)
        with self.agenda.lock:
            self.assertEqual(self.agenda.lock.db.execute('SELECT COUNT(*) FROM cascade_events').fetchone()[0],1)

    def test_07_reboot_before_call(self):
        self.stage();self.reboot()
        self.assertEqual(self.advance.recover()[0].status,'confirmed')
        self.assertEqual(self.original().slot_id,'s0')

    def test_08_reboot_after_external_commit(self):
        self.stage()
        with self.assertRaises(SimulatedInterruption):
            self.advance.process('adv-1',interrupt_at='after_external')
        self.assertEqual(self.original().slot_id,'s3')
        self.reboot()
        self.assertEqual(self.advance.recover()[0].status,'confirmed')
        self.assertEqual(self.provider.revision(self.event()[0]),2)

    def test_09_reboot_after_saga_commit(self):
        self.stage()
        with self.assertRaises(BridgeInterruption):
            self.advance.process('adv-1',interrupt_at='after_saga')
        self.assertEqual(self.original().slot_id,'s3')
        self.reboot()
        self.assertEqual(self.advance.recover()[0].status,'confirmed')
        self.assertEqual(self.provider.revision(self.event()[0]),2)

    def test_10_external_conflict_marks_review_preserves_booking(self):
        self.stage()
        cal,event=self.event()
        self.provider.change(operation='create',calendar_id=cal,event_id='other',
            professional_id='prof',unit_id='unit',start=START+timedelta(hours=4),
            end=START+timedelta(hours=5),idempotency_key='another',expected_revision=1)
        p=self.advance.process('adv-1')
        self.assertEqual(p.status,'review_required')
        self.assertEqual(self.original().slot_id,'s3')
        self.assertTrue(DurableAgenda.open(self.path,'a').internal_holds)

    def test_11_external_changes_after_success_require_review(self):
        self.stage()
        with self.assertRaises(BridgeInterruption):
            self.advance.process('adv-1',interrupt_at='after_saga')
        cal,event=self.event()
        self.provider.change(operation='cancel',calendar_id=cal,event_id=event,
            professional_id='prof',unit_id='unit',start=START,
            end=START+timedelta(hours=1),idempotency_key='cancel-outside',
            expected_revision=2,expected_event_version=2)
        p=self.advance.process('adv-1')
        self.assertEqual((p.status,p.reason),('review_required','MOVE_MIRROR_DIVERGED'))
        self.assertEqual(self.original().slot_id,'s3')
        self.assertEqual(self.advance.recover(),())

    def test_12_same_offer_other_request_refused(self):
        self.stage()
        with self.assertRaises(AdvanceRejected):self.stage('other-request')

    def test_13_request_id_immutable(self):
        self.stage()
        with self.assertRaises(AdvanceRejected):self.stage('adv-1',target='s1')

    def test_14_cannot_advance_unbound_old_booking(self):
        with self.agenda.lock:
            self.agenda.bookings['manual']=Booking('manual','p1','svc','s2')
        newoffer=self.agenda.create_offer('p1',now=NOW)
        with self.assertRaises(AdvanceRejected):
            self.advance.stage(newoffer.offer_id,'s1','manual-move',now=NOW)

    def test_15_eligibility_stale_rejected(self):
        with self.agenda.lock:
            self.agenda.slots['s0']=Slot('s0','svc','prof','unit',START,
                                         START+timedelta(hours=1),source_version='different')
        with self.assertRaises(AdvanceRejected):self.stage()

    def test_16_cannot_use_target_later_than_original(self):
        with self.assertRaises(AdvanceRejected):self.stage(target='s3')

    def test_17_unexpected_calendar_event_mutation_rejected_before_stage(self):
        cal,event=self.event()
        self.provider.change(operation='move',calendar_id=cal,event_id=event,
            professional_id='prof',unit_id='unit',start=START+timedelta(hours=4),
            end=START+timedelta(hours=5),idempotency_key='outside-move',
            expected_revision=1,expected_event_version=1)
        with self.assertRaises(AdvanceRejected):self.stage()

    def test_18_second_automatic_advance_blocked_but_patient_request_allowed(self):
        self.advance.submit(self.offer.offer_id,'s2','adv-1',now=NOW)
        self.reboot()
        self.assertIsNone(self.agenda.create_offer('p0',now=NOW))
        second=self.agenda.create_patient_requested_offer('p0',now=NOW)
        p=self.advance.submit(second.offer_id,'s1','adv-2',now=NOW)
        self.assertEqual(p.status,'confirmed')
        self.assertEqual(self.original().slot_id,'s1')
        self.assertEqual(self.provider.revision(self.event()[0]),3)
        self.assertEqual(len(self.provider.events(self.event()[0])),1)
        self.assertEqual(self.advance.status('adv-2').freed_slot_id,'s2')
        self.assertIsNone(self.agenda.create_offer('p0',now=NOW))

    def test_19_other_clinic_cannot_view_request(self):
        DurableAgenda.create(self.path,'b',fixture())
        other=AdvanceBridge(self.path,'b',self.saga)
        self.stage()
        with self.assertRaises(LookupError):other.status('adv-1')
        self.assertEqual(other.recover(),())

    def test_20_replay_concurrent(self):
        self.stage()
        with ThreadPoolExecutor(max_workers=5) as pool:
            results=list(pool.map(lambda _:self.advance.process('adv-1'),range(5)))
        self.assertTrue(all(x.status=='confirmed' for x in results))
        self.assertEqual(self.provider.revision(self.event()[0]),2)
        self.assertEqual(self.original().slot_id,'s0')

    def test_21_integrity_missing_hold_detected(self):
        self.stage()
        with self.agenda.lock:self.agenda.internal_holds={}
        self.assertIn('advance_pending_hold_missing_or_changed',inspect_agenda(self.agenda)['issues'])

    def test_22_hold_not_lost_in_external_snapshot_refresh(self):
        self.stage()
        self.agenda.replace_external_blockers([],now=NOW)
        self.assertTrue(DurableAgenda.open(self.path,'a').internal_holds)

    def test_23_no_compensation_on_internal_tamper(self):
        self.stage()
        with self.assertRaises(BridgeInterruption):self.advance.process('adv-1',interrupt_at='after_saga')
        with self.agenda.lock:
            self.agenda.offers[self.offer.offer_id].status='stale'
        p=self.advance.process('adv-1')
        self.assertEqual(p.status,'review_required')
        self.assertEqual(self.original().slot_id,'s3')

    def test_24_original_patient_consented_before_offer(self):
        from dataclasses import replace
        with self.agenda.lock:
            p=self.agenda.patients['p0']
            self.agenda.patients['p0']=replace(p,contact_authorized=False)
        with self.assertRaises(AdvanceRejected):self.stage()

    def test_25_rejection_does_not_create_fake_vacancy(self):
        self.stage()
        cal,event=self.event()
        self.provider.change(operation='create',calendar_id=cal,event_id='other',
            professional_id='prof',unit_id='unit',start=START+timedelta(hours=4),
            end=START+timedelta(hours=5),idempotency_key='other-2',expected_revision=1)
        self.advance.process('adv-1')
        with self.agenda.lock:
            events=self.agenda.lock.db.execute('SELECT COUNT(*) FROM cascade_events').fetchone()[0]
        self.assertEqual(events,0)

    def test_26_recovery_after_before_external_crash(self):
        self.stage()
        with self.assertRaises(SimulatedInterruption):
            self.advance.process('adv-1',interrupt_at='before_external')
        self.assertEqual(self.original().slot_id,'s3')
        self.reboot()
        self.assertEqual(self.advance.recover()[0].status,'confirmed')

    def test_27_recovery_after_receipt_crash(self):
        self.stage()
        with self.assertRaises(SimulatedInterruption):
            self.advance.process('adv-1',interrupt_at='after_receipt')
        self.reboot()
        self.assertEqual(self.advance.recover()[0].status,'confirmed')
        self.assertEqual(self.provider.revision(self.event()[0]),2)

    def test_28_recovery_before_local_commit(self):
        self.stage()
        with self.assertRaises(SimulatedInterruption):
            self.advance.process('adv-1',interrupt_at='before_local_commit')
        self.reboot()
        self.assertEqual(self.advance.recover()[0].status,'confirmed')
        self.assertEqual(self.provider.revision(self.event()[0]),2)

    def test_29_local_tx_rolls_back_if_queue_fails(self):
        from unittest.mock import patch
        from nexus_adaptacao.cascade import CascadeEngine
        self.stage()
        with patch.object(CascadeEngine,'_enqueue',side_effect=sqlite3.OperationalError('simulated')):
            with self.assertRaises(sqlite3.OperationalError):self.advance.process('adv-1')
        # Mock external change succeeded, but the local booking and hold remain.
        self.assertEqual(self.original().slot_id,'s3')
        self.assertTrue(DurableAgenda.open(self.path,'a').internal_holds)
        self.assertEqual(self.advance.status('adv-1').status,'pending_external')
        self.reboot()
        self.assertEqual(self.advance.recover()[0].status,'confirmed')
        self.assertEqual(self.original().slot_id,'s0')

    def test_30_atomic_journal_and_booking_on_restart(self):
        self.stage()
        self.advance.process('adv-1')
        self.reboot()
        with self.agenda.lock:
            row=self.agenda.lock.db.execute('SELECT status FROM cascade_jobs WHERE slot_id=?',('s3',)).fetchone()
        self.assertEqual(row[0],'ready')
        self.assertEqual(self.original().slot_id,'s0')
        self.assertEqual(self.advance.recover(),())

    def test_31_broken_binding_to_old_slot_rejected(self):
        with self.agenda.lock:
            # Represents a manual local change outside protected workflow.
            current=next(b for b in self.agenda.bookings.values() if b.patient_token=='p0')
            from dataclasses import replace
            self.agenda.bookings[current.booking_id]=replace(current,slot_id='s2')
        with self.assertRaises(AdvanceRejected):self.stage()

    def test_32_original_booking_changed_while_external_pending(self):
        self.stage()
        with self.assertRaises(BridgeInterruption):
            self.advance.process('adv-1',interrupt_at='after_saga')
        with self.agenda.lock:
            from dataclasses import replace
            current=next(b for b in self.agenda.bookings.values() if b.patient_token=='p0')
            self.agenda.bookings[current.booking_id]=replace(current,slot_id='s2')
        p=self.advance.process('adv-1')
        self.assertEqual(p.status,'review_required')
        self.assertEqual(self.original().slot_id,'s2')
        self.assertTrue(DurableAgenda.open(self.path,'a').internal_holds)

    def test_33_other_patient_cannot_accept_held_target(self):
        other=self.agenda.create_offer('p1',now=NOW)
        self.stage()
        self.assertEqual(self.agenda.respond(other.offer_id,'s0',now=NOW).status,'rejected')

    def test_34_old_slot_not_freed_until_local_confirmed(self):
        self.stage()
        with self.assertRaises(BridgeInterruption):
            self.advance.process('adv-1',interrupt_at='after_saga')
        self.assertEqual(self.original().slot_id,'s3')
        self.assertNotIn('s3', [x.slot_id for x in self.agenda.available_for('p1',now=NOW)])
        self.assertEqual(self.advance.process('adv-1').status,'confirmed')
        self.assertIn('s3', [x.slot_id for x in self.agenda.available_for('p1',now=NOW)])

    def test_35_multiple_pending_advances_for_one_booking_refused(self):
        self.stage()
        with self.assertRaises(AdvanceRejected):
            self.advance.stage(self.offer.offer_id,'s1','adv-2',now=NOW)
        self.assertEqual(self.advance.status('adv-1').status,'pending_external')

    def test_36_review_case_has_no_new_booking_revenue(self):
        self.stage()
        cal,event=self.event()
        self.provider.change(operation='cancel',calendar_id=cal,event_id=event,
           professional_id='prof',unit_id='unit',start=START+timedelta(hours=3),
           end=START+timedelta(hours=4),expected_revision=1,
           expected_event_version=1,idempotency_key='external-cancel')
        p=self.advance.process('adv-1')
        self.assertEqual(p.status,'review_required')
        self.assertEqual(self.agenda.active_count(),1)
        with self.agenda.lock:
            self.assertEqual(self.agenda.lock.db.execute('SELECT COUNT(*) FROM cascade_events').fetchone()[0],0)

    def test_37_no_advance_before_new_booking_exists(self):
        ghost=self.agenda.create_offer('p1',now=NOW)
        with self.assertRaises(AdvanceRejected):
            self.advance.stage(ghost.offer_id,'s0','ghost',now=NOW)

    def test_38_no_advance_to_blocked_slot(self):
        from dataclasses import replace
        with self.agenda.lock:
            self.agenda.slots['s0']=replace(self.agenda.slots['s0'],status='blocked')
        with self.assertRaises(AdvanceRejected):self.stage()

    def test_39_no_advance_to_different_unit_or_provider(self):
        from dataclasses import replace
        with self.agenda.lock:
            self.agenda.slots['s0']=replace(self.agenda.slots['s0'],unit_id='another')
            self.agenda.offers[self.offer.offer_id].slot_snapshots['s0']=self.agenda.slots['s0']
        with self.assertRaises(AdvanceRejected):self.stage()

    def test_40_summary_stays_not_sent(self):
        result=self.advance.submit(self.offer.offer_id,'s0','adv-1',now=NOW)
        self.assertTrue(result.demo_only)
        self.assertFalse(result.google_written)
        self.assertEqual(result.messages_sent,0)

    def _identity(self,clinic='a',role='operator'):
        from nexus_adaptacao.access import AccessIdentity
        return AccessIdentity(clinic,role,'fictional',NOW+timedelta(hours=1))

    def _service(self,*,enabled=True):
        from nexus_adaptacao.scheduling_service import SchedulingService
        return SchedulingService(self.path,refresh=lambda *args: None,
                                 advance_bridge=self.advance if enabled else None)

    def test_41_service_requires_opt_in(self):
        with self.assertRaises(ValueError):
            self._service(enabled=False).execute(self._identity(),'advance_reserve',
                {'offer_id':self.offer.offer_id,'option_id':'s0','request_id':'adv'},now=NOW)

    def test_42_service_operator_can_stage(self):
        p=self._service().execute(self._identity(),'advance_reserve',
          {'offer_id':self.offer.offer_id,'option_id':'s0','request_id':'adv'},now=NOW)
        self.assertEqual(p['status'],'pending_external')
        self.assertFalse(p['google_written'])

    def test_43_service_operator_can_finish(self):
        self.stage()
        result=self._service().execute(self._identity(),'advance_finish',
                  {'request_id':'adv-1'},now=NOW)
        self.assertEqual(result['status'],'confirmed')
        self.assertEqual(self.original().slot_id,'s0')

    def test_44_service_status(self):
        self.stage()
        self.assertEqual(self._service().execute(self._identity(),'advance_status',
                         {'request_id':'adv-1'},now=NOW)['status'],'pending_external')

    def test_45_service_recover(self):
        self.stage()
        result=self._service().execute(self._identity(),'advance_recover',{},now=NOW)
        self.assertEqual(result['requests'][0]['status'],'confirmed')
        self.assertTrue(result['demo_only'])

    def test_46_service_viewer_denied(self):
        with self.assertRaises(PermissionError):
            self._service().execute(self._identity(role='viewer'),'advance_reserve',
                  {'offer_id':self.offer.offer_id,'option_id':'s0','request_id':'adv'},now=NOW)

    def test_47_service_other_clinic_denied(self):
        with self.assertRaises(PermissionError):
            self._service().execute(self._identity(clinic='b'),'advance_recover',{},now=NOW)

    def test_48_service_rejects_extra_payload_fields(self):
        with self.assertRaises(ValueError):
            self._service().execute(self._identity(),'advance_recover',{'clinic':'b'},now=NOW)

    def test_49_cannot_reuse_create_request_for_move(self):
        with self.assertRaises(AdvanceRejected):
            self.advance.stage(self.offer.offer_id,'s0','create-0',now=NOW)
        self.assertEqual(self.advance.recover(),())
        self.assertEqual(self.original().slot_id,'s3')

    def test_50_local_click_cannot_bypass_advance_gateway(self):
        with self.assertRaisesRegex(ValueError,'Protected workflow'):
            self._service().execute(self._identity(),'click',
                {'patient':'p0','offer_id':self.offer.offer_id,'option_id':'s0'},now=NOW)
        self.assertEqual(self.original().slot_id,'s3')

    def test_51_local_cancel_cannot_bypass_external_gateway(self):
        with self.assertRaisesRegex(ValueError,'Protected workflow'):
            self._service().execute(self._identity(),'cancel',
                {'booking_id':self.original().booking_id},now=NOW)
        self.assertEqual(self.original().slot_id,'s3')

    def test_52_unprotected_mode_rejects_legacy_multislot_offer(self):
        # This fixture's manually prepared offer contains several options.
        # Disabling the external bridge does not disable the coordinator's
        # single-slot guard; no local booking can be confirmed through it.
        self.assertGreater(len(self.offer.option_ids),1)
        result=self._service(enabled=False).execute(self._identity(),'click',
            {'patient':'p0','offer_id':self.offer.offer_id,'option_id':'s0'},now=NOW)
        self.assertEqual((result['status'],result['reason']),
                         ('rejected','single_slot_policy'))
        self.assertEqual(self.original().slot_id,'s3')
        self.assertFalse(result['google_written'])
        self.assertEqual(result['messages_sent'],0)

    def test_53_unprotected_mode_single_option_stays_local_only(self):
        # Normalize the synthetic offer BEFORE invoking the local-only path.
        # This is a single offered choice, not an exception to the guard.
        with self.agenda.lock:
            offer=self.agenda.offers[self.offer.offer_id]
            offer.option_ids=('s0',)
            offer.slot_snapshots={'s0':offer.slot_snapshots['s0']}
        result=self._service(enabled=False).execute(self._identity(),'click',
            {'patient':'p0','offer_id':self.offer.offer_id,'option_id':'s0'},now=NOW)
        self.assertEqual(result['status'],'local_confirmed')
        self.assertEqual(self.original().slot_id,'s0')
        self.assertFalse(result['google_written'])
        self.assertEqual(result['messages_sent'],0)

if __name__=='__main__':unittest.main()
