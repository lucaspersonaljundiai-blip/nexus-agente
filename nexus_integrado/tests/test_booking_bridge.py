"""Bridge is an opt-in OFFLINE test path, never a public booking endpoint."""
import json
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch
from zoneinfo import ZoneInfo

from nexus_adaptacao.booking_bridge import BookingBridge, BridgeRejected, BridgeInterruption
from nexus_adaptacao.calendar_saga import CalendarSaga, SimulatedInterruption
from nexus_adaptacao.durable_agenda import DurableAgenda
from nexus_adaptacao.mock_calendar_writer import SQLiteMockCalendar
from nexus_adaptacao.rules import Practitioner, ServiceProfile, Slot
from nexus_adaptacao.workflow import SimulatedAgenda, ClientPreference, Booking
from nexus_adaptacao.preference_polls import PreferencePolls

TZ=ZoneInfo('America/Sao_Paulo')
NOW=datetime(2026,10,20,8,tzinfo=TZ)
START=datetime(2026,10,22,10,tzinfo=TZ)


def fixture(clinic='fictional-a', practitioners='prof-a'):
    service=ServiceProfile('svc','physiotherapy',60)
    prof=Practitioner(practitioners,frozenset({'physiotherapy'}))
    slots=[Slot('slot10','svc',practitioners,'unit',START,START+timedelta(hours=1)),
           Slot('slot11','svc',practitioners,'unit',START+timedelta(hours=1),START+timedelta(hours=2))]
    patients=[ClientPreference(x,'svc',True,waiting_for_new_appointment=True)
              for x in ('patient-a','patient-b')]
    return SimulatedAgenda([service],[prof],slots,patients)


class BookingBridgeTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root=Path(self.tmp.name)
        self.path=root/'agenda.sqlite'
        self.local=root/'saga.sqlite'
        self.external=root/'provider.sqlite'
        self.provider=SQLiteMockCalendar(self.external)
        self.saga=CalendarSaga(self.local,self.provider)
        self.agenda=DurableAgenda.create(self.path,'fictional-a',fixture())
        self.bridge=BookingBridge(self.path,'fictional-a',self.saga)
        self.offer=self.agenda.create_offer('patient-a',now=NOW)

    def reboot(self):
        self.provider=SQLiteMockCalendar(self.external)
        self.saga=CalendarSaga(self.local,self.provider)
        self.bridge=BookingBridge(self.path,'fictional-a',self.saga)

    def stage(self, request='request-a', offer=None, slot='slot10'):
        return self.bridge.stage(offer or self.offer.offer_id,slot,request,now=NOW)

    def test_01_stage_is_not_confirmation(self):
        p=self.stage()
        self.assertEqual(p.status,'pending_external')
        self.assertIsNone(p.booking_id)
        self.assertEqual(DurableAgenda.open(self.path,'fictional-a').active_count(),0)
        self.assertEqual(self.provider.events('cal-whatever'),())
        self.assertFalse(p.google_written)

    def test_02_stage_holds_slot_for_other_patient(self):
        second=self.agenda.create_offer('patient-b',now=NOW)
        self.stage()
        menu=DurableAgenda.open(self.path,'fictional-a').available_for('patient-b',now=NOW)
        self.assertEqual([x.slot_id for x in menu],['slot11'])
        self.assertEqual(self.agenda.respond(second.offer_id,'slot10',now=NOW).status,'rejected')

    def test_03_provider_acceptance_commits_booking_only_at_end(self):
        p=self.bridge.submit(self.offer.offer_id,'slot10','r-1',now=NOW)
        self.assertEqual(p.status,'confirmed')
        self.assertEqual(self.bridge.status('r-1'),p)
        a=DurableAgenda.open(self.path,'fictional-a')
        self.assertEqual(a.bookings[p.booking_id].slot_id,'slot10')
        self.assertEqual(a.offers[self.offer.offer_id].status,'accepted')
        self.assertEqual(a.internal_holds,{})
        self.assertEqual(len(self.provider.events(self._calendar_id('r-1'))),1)

    def _calendar_id(self, request='r-1'):
        with self.agenda.lock:
            row=self.agenda.lock.db.execute('''SELECT command_json FROM booking_bridge
                WHERE clinic_id=? AND request_id=?''',('fictional-a',request)).fetchone()
        return json.loads(row[0])['calendar_id']

    def _command(self, req='request-a'):
        with self.agenda.lock:
            row=self.agenda.lock.db.execute('''SELECT command_json FROM booking_bridge
                WHERE clinic_id=? AND request_id=?''',('fictional-a',req)).fetchone()
        return self.saga._deserialize(row[0])

    def test_04_stage_retry_same_identity(self):
        self.stage()
        self.assertEqual(self.stage().status,'pending_external')
        self.assertEqual(self.bridge.summary(),{'pending_external':1})

    def test_05_different_slot_same_request_rejected(self):
        self.stage()
        with self.assertRaises(BridgeRejected):self.stage(slot='slot11')

    def test_06_different_request_same_offer_rejected(self):
        self.stage()
        with self.assertRaises(BridgeRejected):self.stage('req-other')

    def test_07_existing_booking_moves_fail_closed(self):
        with self.agenda.lock:
            self.agenda.bookings['bk1']=Booking('bk1','patient-a','svc','slot11')
            self.agenda.patients['patient-a']=ClientPreference('patient-a','svc',True)
        with self.assertRaises(BridgeRejected):self.stage()
        self.assertEqual(self.bridge.summary(),{})

    def test_08_old_offer_rejected(self):
        with self.assertRaises(BridgeRejected):
            self.bridge.stage(self.offer.offer_id,'nonexistent','req',now=NOW)

    def test_09_offer_expired(self):
        with self.assertRaises(BridgeRejected):
            self.bridge.stage(self.offer.offer_id,'slot10','req',now=NOW+timedelta(hours=1))

    def test_10_unoffered_slot_rejected(self):
        with self.agenda.lock:
            self.agenda.offers[self.offer.offer_id].option_ids=('slot11',)
        with self.assertRaises(BridgeRejected):self.stage()

    def test_11_revoked_contact_rejected(self):
        from dataclasses import replace
        with self.agenda.lock:
            self.agenda.patients['patient-a']=replace(self.agenda.patients['patient-a'],contact_authorized=False)
        with self.assertRaises(BridgeRejected):self.stage()

    def test_12_restart_after_stage(self):
        self.stage()
        self.reboot()
        self.assertEqual(self.bridge.recover()[0].status,'confirmed')
        self.assertEqual(self.bridge.summary(),{'confirmed':1})

    def test_13_interruption_before_external(self):
        self.stage()
        with self.assertRaises(SimulatedInterruption):
            self.bridge.process('request-a',interrupt_at='before_external')
        self.assertEqual(self.bridge.status('request-a').status,'pending_external')
        self.reboot()
        self.assertEqual(self.bridge.recover()[0].status,'confirmed')

    def test_14_interruption_after_external_commit(self):
        self.stage()
        with self.assertRaises(SimulatedInterruption):
            self.bridge.process('request-a',interrupt_at='after_external')
        self.assertEqual(self.bridge.status('request-a').status,'pending_external')
        self.assertEqual(self.provider.revision(self._calendar_id('request-a')),1)
        self.reboot()
        self.assertEqual(self.bridge.recover()[0].status,'confirmed')
        self.assertEqual(self.provider.revision(self._calendar_id('request-a')),1)

    def test_15_interruption_after_receipt(self):
        self.stage()
        with self.assertRaises(SimulatedInterruption):
            self.bridge.process('request-a',interrupt_at='after_receipt')
        self.reboot()
        self.assertEqual(self.bridge.recover()[0].status,'confirmed')

    def test_16_interruption_before_saga_commit(self):
        self.stage()
        with self.assertRaises(SimulatedInterruption):
            self.bridge.process('request-a',interrupt_at='before_local_commit')
        self.reboot()
        self.assertEqual(self.bridge.recover()[0].status,'confirmed')

    def test_17_interruption_after_saga_commit(self):
        self.stage()
        with self.assertRaises(BridgeInterruption):
            self.bridge.process('request-a',interrupt_at='after_saga')
        self.assertEqual(self.saga.status('fictional-a','request-a').status,'committed')
        self.assertEqual(self.bridge.status('request-a').status,'pending_external')
        self.assertEqual(self.agenda.active_count(),0)
        self.reboot()
        self.assertEqual(self.bridge.recover()[0].status,'confirmed')
        self.assertEqual(self.provider.revision(self._calendar_id('request-a')),1)

    def test_18_duplicate_resume_stable(self):
        self.stage()
        a=self.bridge.process('request-a')
        b=self.bridge.process('request-a')
        self.assertEqual(a,b)
        self.assertEqual(self.bridge.summary(),{'confirmed':1})
        self.assertEqual(self.agenda.active_count(),1)

    def test_19_revision_conflict_requires_review_and_hold(self):
        self.stage()
        c=self._command()
        self.provider.change(operation='create',calendar_id=c.calendar_id,event_id='other-event',
             professional_id=c.professional_id,unit_id=c.unit_id,
             start=c.end,end=c.end+timedelta(hours=1),idempotency_key='other-1',expected_revision=0)
        p=self.bridge.process('request-a')
        self.assertEqual(p.status,'review_required')
        self.assertEqual(p.reason,'EXTERNAL_REVIEW_REQUIRED')
        a=DurableAgenda.open(self.path,'fictional-a')
        self.assertEqual(a.active_count(),0)
        self.assertTrue(a.internal_holds)
        self.assertEqual(self.bridge.recover(),())

    def test_20_external_state_drift_requires_review(self):
        self.stage()
        with self.assertRaises(BridgeInterruption):
            self.bridge.process('request-a',interrupt_at='after_saga')
        c=self._command()
        self.provider.change(operation='cancel',calendar_id=c.calendar_id,event_id=c.event_id,
             professional_id=c.professional_id,unit_id=c.unit_id,
             start=c.start,end=c.end,idempotency_key='other-cancel',
             expected_revision=1,expected_event_version=1)
        p=self.bridge.process('request-a')
        self.assertEqual((p.status,p.reason),('review_required','BRIDGE_MIRROR_DIVERGED'))
        self.assertTrue(DurableAgenda.open(self.path,'fictional-a').internal_holds)

    def test_21_offer_tampering_after_external_requires_review(self):
        self.stage()
        with self.assertRaises(BridgeInterruption):
            self.bridge.process('request-a',interrupt_at='after_saga')
        with self.agenda.lock:
            self.agenda.offers[self.offer.offer_id].status='stale'
        p=self.bridge.process('request-a')
        self.assertEqual((p.status,p.reason),('review_required','BRIDGE_MIRROR_DIVERGED'))
        self.assertEqual(self.agenda.active_count(),0)

    def test_22_slot_snapshot_tampering_after_external_requires_review(self):
        from dataclasses import replace
        self.stage()
        with self.assertRaises(BridgeInterruption):
            self.bridge.process('request-a',interrupt_at='after_saga')
        with self.agenda.lock:
            self.agenda.slots['slot10']=replace(self.agenda.slots['slot10'],source_version='changed')
        p=self.bridge.process('request-a')
        self.assertEqual(p.status,'review_required')
        self.assertEqual(self.agenda.active_count(),0)

    def test_23_readonly_wrong_clinic_not_found(self):
        self.stage()
        DurableAgenda.create(self.path,'fictional-b',fixture(practitioners='prof-b'))
        other=BookingBridge(self.path,'fictional-b',self.saga)
        with self.assertRaises(LookupError):other.status('request-a')
        self.assertEqual(other.recover(),())

    def test_24_external_refresh_cannot_delete_internal_hold(self):
        self.stage()
        self.agenda.replace_external_blockers([],now=NOW)
        a=DurableAgenda.open(self.path,'fictional-a')
        self.assertEqual(len(a.internal_holds),1)
        self.assertEqual([s.slot_id for s in a.available_for('patient-b',now=NOW)],['slot11'])

    def test_25_patient_cannot_stage_second_offer_during_pending(self):
        second=self.agenda.create_offer('patient-a',now=NOW)
        self.stage()
        with self.assertRaises(BridgeRejected):
            self.bridge.stage(second.offer_id,'slot11','different',now=NOW)

    def test_26_legacy_schema_without_holds_opens_and_migrates(self):
        from nexus_adaptacao.durable_agenda import _encode
        with sqlite3.connect(self.path) as db:
            old=json.loads(db.execute('SELECT payload FROM agenda_state').fetchone()[0])
            old.pop('internal_holds')
            db.execute('UPDATE agenda_state SET payload=?',(json.dumps(old),))
        self.assertEqual(DurableAgenda.open(self.path,'fictional-a').internal_holds,{})
        self.stage()
        self.assertTrue(DurableAgenda.open(self.path,'fictional-a').internal_holds)

    def test_27_unknown_timeout_keeps_pending(self):
        self.stage()
        with patch.object(self.provider,'change',side_effect=TimeoutError('no connection')):
            with self.assertRaises(TimeoutError):self.bridge.process('request-a')
        self.assertEqual(self.bridge.status('request-a').status,'pending_external')
        self.assertEqual(self.bridge.recover()[0].status,'confirmed')

    def test_28_concurrent_recovery_same_request_once(self):
        self.stage()
        def run(_):return self.bridge.process('request-a').status
        with ThreadPoolExecutor(max_workers=6) as pool:
            statuses=list(pool.map(run,range(12)))
        self.assertEqual(statuses,['confirmed']*12)
        self.assertEqual(self.provider.revision(self._calendar_id('request-a')),1)
        self.assertEqual(self.agenda.active_count(),1)

    def test_29_stage_two_patients_same_slot_only_one_wins(self):
        second=self.agenda.create_offer('patient-b',now=NOW)
        def attempt(args):
            try:self.bridge.stage(args[0],'slot10',args[1],now=NOW);return 'held'
            except BridgeRejected:return 'rejected'
        with ThreadPoolExecutor(max_workers=2) as pool:
            res=list(pool.map(attempt,[(self.offer.offer_id,'r-a'),(second.offer_id,'r-b')]))
        self.assertCountEqual(res,['held','rejected'])

    def test_30_invalid_clinic_and_request(self):
        with self.assertRaises(BridgeRejected):BookingBridge(self.path,'',self.saga)
        with self.assertRaises(BridgeRejected):self.stage(request='')
        with self.assertRaises(ValueError):self.bridge.recover(limit=0)

    def test_31_no_messages_or_google_writes_ever(self):
        result=self.bridge.submit(self.offer.offer_id,'slot10','rq',now=NOW)
        self.assertTrue(result.demo_only)
        self.assertEqual(result.messages_sent,0)
        self.assertFalse(result.google_written)

    def test_32_start_waiting_with_poll_ui(self):
        menu=PreferencePolls(self.agenda,refresh=lambda _:None).choose('patient-a',now=NOW,time='10:00')
        p=self.bridge.submit(menu.offer_id,'slot10','poll-request',now=NOW)
        self.assertEqual(p.status,'confirmed')
        self.assertEqual(DurableAgenda.open(self.path,'fictional-a').active_count(),1)

    def test_33_staged_offer_is_not_accepted_by_legacy_click(self):
        self.stage()
        response=self.agenda.respond(self.offer.offer_id,'slot10',now=NOW)
        self.assertEqual(response.status,'rejected')
        self.assertEqual(self.agenda.active_count(),0)

    def test_34_local_confirmation_failure_does_not_mark_confirmed(self):
        self.stage()
        with self.assertRaises(BridgeInterruption):
            self.bridge.process('request-a',interrupt_at='after_saga')
        # A different, externally untracked booking got inserted by a local
        # operator while the saga was in flight. The old click cannot win.
        with self.agenda.lock:
            self.agenda.bookings['manual']=Booking('manual','patient-a','svc','slot11')
        p=self.bridge.process('request-a')
        self.assertEqual((p.status,p.reason),('review_required','LOCAL_CONFIRMATION_REJECTED'))
        a=DurableAgenda.open(self.path,'fictional-a')
        self.assertEqual(list(a.bookings),['manual'])
        self.assertTrue(a.internal_holds)

    def test_35_limit_and_explicit_recovery_only(self):
        self.stage()
        self.assertEqual(self.bridge.recover(limit=1)[0].status,'confirmed')
        self.assertEqual(self.bridge.recover(),())

    def test_36_requested_status_is_distinct_and_durable(self):
        p=self.bridge.request(self.offer.offer_id,'slot10','r',now=NOW)
        self.assertEqual(p.status,'requested')
        self.assertIsNone(p.booking_id)
        self.assertEqual(self.agenda.active_count(),0)
        self.assertFalse(DurableAgenda.open(self.path,'fictional-a').internal_holds)
        self.reboot()
        self.assertEqual(self.bridge.status('r').status,'requested')
        self.assertEqual(self.bridge.recover(),())
        self.assertEqual(self.bridge.stage(self.offer.offer_id,'slot10','r',now=NOW).status,'pending_external')
        self.assertEqual(self.bridge.process('r').status,'confirmed')

    def test_37_requested_does_not_block_slot_for_other_patient(self):
        self.bridge.request(self.offer.offer_id,'slot10','r',now=NOW)
        self.assertIn('slot10',[x.slot_id for x in self.agenda.available_for('patient-b',now=NOW)])
        self.assertEqual(self.bridge.status('r').status,'requested')

    def test_38_requested_no_automatic_external_work(self):
        self.bridge.request(self.offer.offer_id,'slot10','r',now=NOW)
        self.assertEqual(self.bridge.recover(),())
        self.assertEqual(self.provider.revision('whatever'),0)

    def test_39_requested_cannot_be_reused_for_other_offer(self):
        self.bridge.request(self.offer.offer_id,'slot10','r',now=NOW)
        with self.assertRaises(BridgeRejected):
            self.bridge.request(self.offer.offer_id,'slot11','r',now=NOW)
        with self.assertRaises(BridgeRejected):
            self.bridge.stage(self.offer.offer_id,'slot11','r',now=NOW)

    def test_40_requested_expires_before_staging(self):
        self.bridge.request(self.offer.offer_id,'slot10','r',now=NOW)
        with self.assertRaises(BridgeRejected):
            self.bridge.stage(self.offer.offer_id,'slot10','r',now=NOW+timedelta(hours=1))
        self.assertEqual(self.bridge.status('r').status,'requested')
        self.assertEqual(self.agenda.active_count(),0)

    def test_41_requested_cannot_steal_newer_local_reservation(self):
        self.bridge.request(self.offer.offer_id,'slot10','r',now=NOW)
        self.agenda.create_offer('patient-b',now=NOW)
        with self.agenda.lock:
            self.agenda.bookings['later']=Booking('later','patient-b','svc','slot10')
        with self.assertRaises(BridgeRejected):
            self.bridge.stage(self.offer.offer_id,'slot10','r',now=NOW)
        self.assertEqual(self.bridge.status('r').status,'requested')

    def test_42_staged_patient_cannot_see_more_poll_options(self):
        self.stage()
        self.assertEqual(self.agenda.available_for('patient-a',now=NOW),())

    def test_43_bridge_status_counted_as_healthy_in_integrity(self):
        from nexus_adaptacao.integrity import inspect_agenda
        self.stage()
        result=inspect_agenda(self.agenda)
        self.assertEqual(result['status'],'consistent_local_state')
        self.assertEqual(result['staged_requests'],1)
        self.assertEqual(result['active_bookings'],0)
        self.assertEqual(result['issues'],{})

    def test_44_orphan_hold_is_detected(self):
        from nexus_adaptacao.integrity import inspect_agenda
        self.stage()
        with self.agenda.lock:
            self.agenda.lock.db.execute('DELETE FROM booking_bridge WHERE clinic_id=?',('fictional-a',))
        result=inspect_agenda(self.agenda)
        self.assertEqual(result['issues']['bridge_orphan_hold'],1)

    def test_45_pending_hold_missing_triggers_review_check(self):
        from nexus_adaptacao.integrity import inspect_agenda
        self.stage()
        with self.agenda.lock:
            self.agenda.internal_holds.clear()
        self.assertEqual(inspect_agenda(self.agenda)['issues']['bridge_pending_hold_missing_or_changed'],1)

    def test_46_invalid_preexisting_booking_blocks_stage(self):
        self.agenda.create_offer('patient-b',now=NOW)
        with self.agenda.lock:
            self.agenda.bookings['bad1']=Booking('bad1','patient-b','svc','slot10')
            self.agenda.bookings['bad2']=Booking('bad2','patient-b','svc','slot11')
        with self.assertRaisesRegex(BridgeRejected,'integrity'):
            self.stage()
        self.assertEqual(self.bridge.summary(),{})

    def test_47_multiple_clinics_request_ids_are_tenant_scoped(self):
        other=DurableAgenda.create(self.path,'fictional-b',fixture(practitioners='prof-b'))
        second=other.create_offer('patient-a',now=NOW)
        other_bridge=BookingBridge(self.path,'fictional-b',self.saga)
        self.bridge.submit(self.offer.offer_id,'slot10','shared',now=NOW)
        other_bridge.submit(second.offer_id,'slot10','shared',now=NOW)
        self.assertEqual(self.bridge.status('shared').status,'confirmed')
        self.assertEqual(other_bridge.status('shared').status,'confirmed')
        self.assertEqual(DurableAgenda.open(self.path,'fictional-b').active_count(),1)

    def test_48_summary_counts_each_state_correctly(self):
        self.bridge.request(self.offer.offer_id,'slot10','r1',now=NOW)
        self.assertEqual(self.bridge.summary(),{'requested':1})
        self.bridge.stage(self.offer.offer_id,'slot10','r1',now=NOW)
        self.assertEqual(self.bridge.summary(),{'pending_external':1})
        self.bridge.process('r1')
        self.assertEqual(self.bridge.summary(),{'confirmed':1})

    def test_49_stress_repeated_reboots_exactly_one_booking(self):
        self.stage()
        for stage in ('before_external','after_external','after_receipt','before_local_commit','after_saga'):
            try:self.bridge.process('request-a',interrupt_at=stage)
            except (SimulatedInterruption,BridgeInterruption):pass
            self.reboot()
            if self.bridge.status('request-a').status=='confirmed':break
        self.assertEqual(self.bridge.recover()[0].status if self.bridge.summary().get('pending_external') else 'confirmed','confirmed')
        self.assertEqual(self.agenda.active_count(),1)

    def test_50_application_service_roles_and_states(self):
        from nexus_adaptacao.scheduling_service import SchedulingService
        from nexus_adaptacao.access import AccessStore
        access=AccessStore(Path(self.tmp.name)/'access.sqlite')
        operator=access.authenticate(access.issue('fictional-a',role='operator',now=NOW).secret,now=NOW)
        svc=SchedulingService(self.path,lambda agenda,now:None,confirmation_bridge=self.bridge)
        data={'offer_id':self.offer.offer_id,'option_id':'slot10','request_id':'svc-req'}
        result=svc.execute(operator,'confirm_request',data,now=NOW)
        self.assertEqual(result['status'],'requested')
        self.assertEqual(svc.execute(operator,'confirm_reserve',data,now=NOW)['status'],'pending_external')
        self.assertEqual(svc.execute(operator,'confirm_finish',{'request_id':'svc-req'},now=NOW)['status'],'confirmed')
        self.assertFalse(svc.execute(operator,'confirm_status',{'request_id':'svc-req'},now=NOW)['google_written'])

    def test_51_application_service_disallows_viewer_or_other_clinic(self):
        from nexus_adaptacao.scheduling_service import SchedulingService
        from nexus_adaptacao.access import AccessStore
        access=AccessStore(Path(self.tmp.name)/'access.sqlite')
        viewer=access.authenticate(access.issue('fictional-a',role='viewer',now=NOW).secret,now=NOW)
        other=access.authenticate(access.issue('fictional-b',role='operator',now=NOW).secret,now=NOW)
        svc=SchedulingService(self.path,lambda agenda,now:None,confirmation_bridge=self.bridge)
        for identity in (viewer,other):
            with self.assertRaises(PermissionError):
                svc.execute(identity,'confirm_status',{'request_id':'r'},now=NOW)

    def test_52_staged_confirmation_requires_explicit_configuration(self):
        from nexus_adaptacao.scheduling_service import SchedulingService
        from nexus_adaptacao.access import AccessStore
        access=AccessStore(Path(self.tmp.name)/'access.sqlite')
        op=access.authenticate(access.issue('fictional-a',role='operator',now=NOW).secret,now=NOW)
        svc=SchedulingService(self.path,lambda agenda,now:None)
        with self.assertRaises(ValueError):
            svc.execute(op,'confirm_status',{'request_id':'r'},now=NOW)

    def test_53_staged_actions_require_exact_fields(self):
        from nexus_adaptacao.scheduling_service import SchedulingService
        from nexus_adaptacao.access import AccessStore
        access=AccessStore(Path(self.tmp.name)/'access.sqlite')
        op=access.authenticate(access.issue('fictional-a',role='operator',now=NOW).secret,now=NOW)
        svc=SchedulingService(self.path,lambda agenda,now:None,confirmation_bridge=self.bridge)
        with self.assertRaises(ValueError):
            svc.execute(op,'confirm_status',{'request_id':'r','clinic_id':'fictional-b'},now=NOW)

    def test_54_staged_recovery_service_only_local(self):
        from nexus_adaptacao.scheduling_service import SchedulingService
        from nexus_adaptacao.access import AccessStore
        access=AccessStore(Path(self.tmp.name)/'access.sqlite')
        op=access.authenticate(access.issue('fictional-a',role='operator',now=NOW).secret,now=NOW)
        self.stage()
        svc=SchedulingService(self.path,lambda agenda,now:None,confirmation_bridge=self.bridge)
        result=svc.execute(op,'confirm_recover',{},now=NOW)
        self.assertEqual(result['requests'][0]['status'],'confirmed')
        self.assertFalse(result['google_written'])
        self.assertEqual(result['messages_sent'],0)


    def _forge_pending_command(self, **changes):
        from dataclasses import replace
        self.stage()
        command=self._command()
        forged=replace(command,**changes)
        with sqlite3.connect(self.path) as db:
            db.execute('''UPDATE booking_bridge SET command_json=?
                WHERE clinic_id=? AND request_id=?''',
                (self.saga._serialize(forged),'fictional-a','request-a'))
        return command,forged

    def _assert_binding_rejected_without_external_effects(self, expected_reason):
        state=self.bridge.process('request-a')
        self.assertEqual((state.status,state.reason),('review_required',expected_reason))
        self.assertEqual(self.agenda.active_count(),0)
        with self.agenda.lock:
            self.assertEqual(len(self.agenda.internal_holds),1)
        self.assertEqual(self.saga.summary('fictional-a'),{})
        self.assertEqual(self.bridge.recover(),())

    def test_55_slot_changes_unit_during_revision_read_fails_closed(self):
        from dataclasses import replace
        genuine=self.provider.revision
        def replace_slot(calendar_id):
            revision=genuine(calendar_id)
            with self.agenda.lock:
                slot=self.agenda.slots['slot10']
                changed=replace(slot,unit_id='other-unit')
                self.agenda.slots['slot10']=changed
                self.agenda.offers[self.offer.offer_id].slot_snapshots['slot10']=changed
            return revision
        with patch.object(self.provider,'revision',side_effect=replace_slot):
            with self.assertRaisesRegex(BridgeRejected,'while provider revision'):
                self.stage()
        self.assertEqual(self.bridge.summary(),{})
        self.assertEqual(self.agenda.internal_holds,{})
        self.assertEqual(self.saga.summary('fictional-a'),{})

    def test_56_slot_source_version_changes_during_revision_read_is_rejected(self):
        from dataclasses import replace
        genuine=self.provider.revision
        def replace_slot(calendar_id):
            revision=genuine(calendar_id)
            with self.agenda.lock:
                slot=self.agenda.slots['slot10']
                changed=replace(slot,source_version='fresh-v2')
                self.agenda.slots['slot10']=changed
                self.agenda.offers[self.offer.offer_id].slot_snapshots['slot10']=changed
            return revision
        with patch.object(self.provider,'revision',side_effect=replace_slot):
            with self.assertRaises(BridgeRejected):
                self.stage()
        self.assertEqual(self.bridge.summary(),{})
        self.assertEqual(self.agenda.active_count(),0)

    def test_57_forged_calendar_before_saga_write_enters_review(self):
        self._forge_pending_command(calendar_id='cal-wrong')
        self._assert_binding_rejected_without_external_effects('COMMAND_SLOT_BINDING_MISMATCH')
        self.assertEqual(self.provider.revision('cal-wrong'),0)

    def test_58_forged_operation_cannot_turn_booking_into_cancel(self):
        self._forge_pending_command(operation='cancel',expected_event_version=1)
        self._assert_binding_rejected_without_external_effects('COMMAND_SLOT_BINDING_MISMATCH')

    def test_59_forged_event_identity_cannot_write_other_event(self):
        self._forge_pending_command(event_id='evt-other-fixture')
        self._assert_binding_rejected_without_external_effects('COMMAND_SLOT_BINDING_MISMATCH')

    def test_60_forged_professional_id_cannot_write_other_calendar(self):
        self._forge_pending_command(professional_id='unrelated-provider')
        self._assert_binding_rejected_without_external_effects('COMMAND_SLOT_BINDING_MISMATCH')

    def test_61_forged_start_time_cannot_create_mismatched_booking(self):
        self._forge_pending_command(start=START+timedelta(minutes=15))
        self._assert_binding_rejected_without_external_effects('COMMAND_SLOT_BINDING_MISMATCH')

    def test_62_forged_end_time_cannot_extend_provider_booking(self):
        self._forge_pending_command(end=START+timedelta(hours=2))
        self._assert_binding_rejected_without_external_effects('COMMAND_SLOT_BINDING_MISMATCH')

    def test_63_forged_event_version_on_create_is_rejected(self):
        self._forge_pending_command(expected_event_version=1)
        self._assert_binding_rejected_without_external_effects('COMMAND_SLOT_BINDING_MISMATCH')

    def test_64_corrupted_json_is_quarantined_without_provider_write(self):
        self.stage()
        with sqlite3.connect(self.path) as db:
            db.execute('''UPDATE booking_bridge SET command_json=?
                WHERE clinic_id=? AND request_id=?''',
                ('{"untrusted":true', 'fictional-a','request-a'))
        self._assert_binding_rejected_without_external_effects('MALFORMED_COMMAND')

    def test_65_missing_slot_enters_review_without_provider_write(self):
        self.stage()
        with self.agenda.lock:
            del self.agenda.slots['slot10']
        self._assert_binding_rejected_without_external_effects('COMMAND_SLOT_MISSING')

    def test_66_stage_without_race_keeps_correct_calendar_binding(self):
        stage=self.stage()
        self.assertEqual(stage.status,'pending_external')
        command=self._command()
        import hashlib
        expected='cal-'+hashlib.sha256(
            ('fictional-a'+'\0'+'prof-a'+'\0'+'unit').encode()).hexdigest()[:48]
        self.assertEqual(command.calendar_id,expected)
        self.assertEqual(self.bridge.process('request-a').status,'confirmed')
        self.assertEqual(self.agenda.active_count(),1)

    def test_67_retry_staged_request_remains_idempotent_after_slot_change(self):
        from dataclasses import replace
        self.stage()
        with self.agenda.lock:
            self.agenda.slots['slot10']=replace(self.agenda.slots['slot10'],
                                                source_version='new')
        self.assertEqual(self.stage().status,'pending_external')
        self.assertEqual(self.bridge.summary(),{'pending_external':1})


    def _assert_prewrite_review(self, code):
        progress=self.bridge.process('request-a')
        self.assertEqual((progress.status,progress.reason),('review_required',code))
        self.assertEqual(self.agenda.active_count(),0)
        self.assertEqual(self.bridge.recover(),())
        self.assertTrue(DurableAgenda.open(self.path,'fictional-a').internal_holds)
        self.assertEqual(self.provider.events(self._calendar_id('request-a')),())

    def test_68_revoked_contact_after_stage_cannot_create_mock_event(self):
        from dataclasses import replace
        self.stage()
        with self.agenda.lock:
            original=self.agenda.patients['patient-a']
            self.agenda.patients['patient-a']=replace(original,contact_authorized=False)
        self._assert_prewrite_review('PREWRITE_PATIENT_INELIGIBLE')

    def test_69_patient_no_longer_waiting_after_stage_is_quarantined(self):
        from dataclasses import replace
        self.stage()
        with self.agenda.lock:
            original=self.agenda.patients['patient-a']
            self.agenda.patients['patient-a']=replace(original,waiting_for_new_appointment=False)
        self._assert_prewrite_review('PREWRITE_PATIENT_INELIGIBLE')

    def test_70_offer_marked_stale_after_stage_blocks_first_external_write(self):
        self.stage()
        with self.agenda.lock:
            self.agenda.offers[self.offer.offer_id].status='stale'
        self._assert_prewrite_review('PREWRITE_OFFER_INVALID')

    def test_71_missing_hold_blocks_provider_creation(self):
        self.stage()
        with self.agenda.lock:
            self.agenda.internal_holds.clear()
        progress=self.bridge.process('request-a')
        self.assertEqual((progress.status,progress.reason),
                         ('review_required','PREWRITE_HOLD_MISMATCH'))
        self.assertEqual(self.saga.summary('fictional-a'),{})
        self.assertEqual(self.agenda.active_count(),0)

    def test_72_tampered_hold_time_blocks_provider_creation(self):
        from dataclasses import replace
        self.stage()
        with self.agenda.lock:
            key=next(iter(self.agenda.internal_holds))
            before=self.agenda.internal_holds[key]
            self.agenda.internal_holds[key]=replace(
                before,start=before.start+timedelta(minutes=1))
        self._assert_prewrite_review('PREWRITE_HOLD_MISMATCH')

    def test_73_tampered_hold_resources_blocks_provider_creation(self):
        from dataclasses import replace
        self.stage()
        with self.agenda.lock:
            key=next(iter(self.agenda.internal_holds))
            old=self.agenda.internal_holds[key]
            self.agenda.internal_holds[key]=replace(
                old,resource_ids=frozenset({'unapproved-test-resource'}))
        self._assert_prewrite_review('PREWRITE_HOLD_MISMATCH')

    def test_74_changed_offer_snapshot_after_stage_blocks_retry(self):
        from dataclasses import replace
        self.stage()
        with self.agenda.lock:
            offer=self.agenda.offers[self.offer.offer_id]
            offer.slot_snapshots['slot10']=replace(
                offer.slot_snapshots['slot10'],source_version='tampered')
        self._assert_prewrite_review('PREWRITE_OFFER_INVALID')

    def test_75_malformed_accepted_at_is_quarantined_before_external_write(self):
        self.stage()
        with sqlite3.connect(self.path) as db:
            db.execute('''UPDATE booking_bridge SET accepted_at='not-a-date'
                WHERE clinic_id=? AND request_id=?''',('fictional-a','request-a'))
        self._assert_prewrite_review('INVALID_ACCEPTED_AT')

    def test_76_accepted_at_outside_offer_lifetime_is_quarantined(self):
        self.stage()
        with self.agenda.lock:
            expired=self.agenda.offers[self.offer.offer_id].expires_at
        with sqlite3.connect(self.path) as db:
            db.execute('''UPDATE booking_bridge SET accepted_at=?
                WHERE clinic_id=? AND request_id=?''',
                (expired.isoformat(),'fictional-a','request-a'))
        self._assert_prewrite_review('PREWRITE_OFFER_INVALID')

    def test_77_interrupted_external_commit_then_revoked_consent_is_review(self):
        from dataclasses import replace
        self.stage()
        with self.assertRaises(SimulatedInterruption):
            self.bridge.process('request-a',interrupt_at='after_external')
        command=self._command()
        self.assertEqual(self.provider.revision(command.calendar_id),1)
        with self.agenda.lock:
            p=self.agenda.patients['patient-a']
            self.agenda.patients['patient-a']=replace(p,contact_authorized=False)
        p=self.bridge.process('request-a')
        self.assertEqual((p.status,p.reason),
                         ('review_required','PREWRITE_PATIENT_INELIGIBLE'))
        self.assertEqual(self.provider.revision(command.calendar_id),1)
        self.assertEqual(self.agenda.active_count(),0)
        self.assertEqual(self.bridge.recover(),())

    def test_78_provider_receipt_committed_before_consent_revoked_fails_local(self):
        from dataclasses import replace
        self.stage()
        with self.assertRaises(BridgeInterruption):
            self.bridge.process('request-a',interrupt_at='after_saga')
        command=self._command()
        with self.agenda.lock:
            p=self.agenda.patients['patient-a']
            self.agenda.patients['patient-a']=replace(p,contact_authorized=False)
        p=self.bridge.process('request-a')
        self.assertEqual(p.status,'review_required')
        self.assertEqual(self.provider.revision(command.calendar_id),1)
        self.assertEqual(self.agenda.active_count(),0)

    def test_79_unmodified_stage_continues_after_restart(self):
        self.stage()
        self.reboot()
        result=self.bridge.recover()
        self.assertEqual(len(result),1)
        self.assertEqual(result[0].status,'confirmed')
        self.assertEqual(self.bridge.summary(),{'confirmed':1})
        self.assertEqual(self.agenda.active_count(),1)


    def test_80_conflicting_saga_journal_is_quarantined_not_retried(self):
        from dataclasses import replace
        self.stage()
        legitimate=self._command()
        forged=replace(legitimate,expected_revision=legitimate.expected_revision+1)
        self.saga.prepare(forged)
        progress=self.bridge.process('request-a')
        self.assertEqual((progress.status,progress.reason),
                         ('review_required','SAGA_COMMAND_REJECTED'))
        self.assertEqual(self.provider.revision(legitimate.calendar_id),0)
        self.assertTrue(self.agenda.internal_holds)
        self.assertEqual(self.bridge.recover(),())

    def test_81_other_pending_booking_recovers_after_journal_mismatch(self):
        from dataclasses import replace
        other=self.agenda.create_offer('patient-b',now=NOW)
        self.stage()
        self.bridge.stage(other.offer_id,'slot11','request-b',now=NOW)
        original=self._command()
        self.saga.prepare(replace(original,expected_revision=1))
        recovered=self.bridge.recover()
        self.assertEqual([p.status for p in recovered],
                         ['review_required','confirmed'])
        self.assertEqual(self.bridge.status('request-a').reason,'SAGA_COMMAND_REJECTED')
        self.assertEqual(self.bridge.status('request-b').status,'confirmed')
        self.assertEqual(self.agenda.active_count(),1)
        self.assertEqual(len(self.agenda.internal_holds),1)
        self.assertEqual(self.bridge.recover(),())

    def test_82_identical_existing_saga_intent_recovers_normally(self):
        self.stage()
        original=self._command()
        self.saga.prepare(original)
        self.assertEqual(self.bridge.recover()[0].status,'confirmed')
        self.assertEqual(self.agenda.active_count(),1)
        self.assertEqual(self.provider.revision(original.calendar_id),1)

if __name__ == '__main__':unittest.main()
