"""Native change journals against explicit disposable PostgreSQL only.

Run serially. Reuses the native TEXT questionnaire → FRESH_INTAKE → BOOKED
fixture, including signed raw inputs, accepted prompts and a closed epoch.
Calendar and Meta ports are synthetic; no provider HTTP is performed. Setup
refuses every database except v7_disposable before applying any inert SQL.
"""
from copy import deepcopy
from dataclasses import asdict,replace
from datetime import timedelta
import hashlib
import hmac
import json
from pathlib import Path
import time
import unittest

from nexus_integrado.nexus_adaptacao.calendar_write_candidate import WriteIntent
from scripts.v8_booking_changes import (
    CalendarObservation,ChangeCoordinator,ChangeOutcome,ChangePolicy,digest,iso,write_intent,
)
from scripts.v8_booking_change_protocol import build_message,inspect_incoming,verify_change_evidence
from scripts.v8_booking_change_store import PgBookingChangeStore
from scripts.v8_booking_origin import load_booking_origin
from tests import test_v8_booking_origin_pg as origin_pg
from tests import test_v8_intake_store as fresh

SESSION=origin_pg.SESSION
ROOT=Path(__file__).resolve().parents[1]


class SyntheticCalendar:
    """Returns exact fresh evidence but never creates an HTTP client."""
    def __init__(self,case):
        self.case=case;self.calls=0;self.reads=0;self.uncertain=False
    def read_current(self,origin,current):
        self.reads+=1
        original=WriteIntent(origin.clinic_id,origin.calendar_id,origin.professional_id,
            origin.unit_id,origin.booking_id,origin.operation_ref,'create',origin.starts_at,origin.ends_at)
        return CalendarObservation(origin.origin_sha256,origin.calendar_id,origin.event_id,
            current.etag if current else '"synthetic-v1"',
            current.starts_at if current else origin.starts_at,current.ends_at if current else origin.ends_at,
            self.case.now(),True,current.provider_intent_sha256 if current else original.fingerprint)
    def availability(self,origin,current):
        start=origin.starts_at+timedelta(hours=2)
        return [dict(slot_id='change-pg-'+str(i),start=iso(start+timedelta(minutes=30*i)),
            end=iso(start+timedelta(minutes=30*(i+1)))) for i in range(3)]
    def applied(self,intent):
        if intent.kind=='CANCEL':
            return ChangeOutcome('APPLIED',intent.event_id,operation_sha256=intent.intent_sha256,
                observed_at=self.case.now())
        original=self.case.origin
        provider=WriteIntent(original.clinic_id,original.calendar_id,original.professional_id,
            original.unit_id,original.booking_id,'v8change-'+intent.intent_sha256[:48],
            'reschedule',intent.target_starts_at,intent.target_ends_at,intent.expected_etag)
        return ChangeOutcome('APPLIED',intent.event_id,'"synthetic-v2"',intent.target_starts_at,
            intent.target_ends_at,intent.intent_sha256,self.case.now(),provider.fingerprint)
    def execute_change(self,origin,intent,*,admission):
        self.case.assertTrue(admission(intent));self.calls+=1
        return ChangeOutcome('UNKNOWN') if self.uncertain else self.applied(intent)
    def reconcile_change(self,origin,intent):
        self.case.assertEqual(intent.kind,'RESCHEDULE')
        self.reads+=1
        return self.applied(intent)


@unittest.skipUnless(fresh.DSN,'Disposable PostgreSQL DSN not configured')
class BookingChangePgTests(unittest.TestCase):
    connect=origin_pg.BookingOriginPgTests.connect
    sql=origin_pg.BookingOriginPgTests.sql
    now=origin_pg.BookingOriginPgTests.now
    signed=origin_pg.BookingOriginPgTests.signed
    input=origin_pg.BookingOriginPgTests.input
    prepare=origin_pg.BookingOriginPgTests.prepare
    complete=origin_pg.BookingOriginPgTests.complete
    verify_complete=origin_pg.BookingOriginPgTests.verify_complete
    deliver=origin_pg.BookingOriginPgTests.deliver
    action=origin_pg.BookingOriginPgTests.action
    book=origin_pg.BookingOriginPgTests.book
    close_epoch=origin_pg.BookingOriginPgTests.close_epoch

    @classmethod
    def setUpClass(cls):
        origin_pg.BookingOriginPgTests.setUpClass.__func__(cls)
        with cls.psycopg.connect(fresh.DSN,autocommit=True) as conn:
            if conn.execute('SELECT current_database()').fetchone()!=('v7_disposable',):
                raise RuntimeError('Refusing non-disposable database')
            conn.execute((ROOT/'migrations'/'v8_booking_changes.sql').read_text())

    def setUp(self):
        origin_pg.BookingOriginPgTests.setUp(self)
        self.book()
        self.origin=load_booking_origin(self.session_store,SESSION,app_secret=fresh.SECRET,
            digest_key=fresh.KEY,now=self.now(),enabled=True)
        self.assertIsNotNone(self.origin)
        self.changes=PgBookingChangeStore(self.connect,current_authority=lambda:True,
            enabled=True,app_secret=fresh.SECRET,digest_key=fresh.KEY)
        self.calendar=SyntheticCalendar(self)
        self.coordinator=ChangeCoordinator(store=self.changes,origin_loader=self.load_origin,
            policy=ChangePolicy(frozenset((SESSION,)),True),calendar=self.calendar,
            app_secret=fresh.SECRET,digest_key=fresh.KEY,current_authority=lambda:True,
            enabled=True,clock=self.now)
        self.sequence=0
        self.original=self.source_rows()

    def load_origin(self,session_id):
        return load_booking_origin(self.session_store,session_id,app_secret=fresh.SECRET,
            digest_key=fresh.KEY,now=self.now(),enabled=True)

    def source_rows(self):
        return {table:self.sql('SELECT row_to_json(t)::text FROM nexus_v7_test.'+table+
            ' t WHERE session_id=%s ORDER BY row_to_json(t)::text',(SESSION,)) for table in (
            'v8_session_sessions','v8_session_booking_claims','v8_session_epochs','v8_session_events','v8_session_outbox')}

    def packet(self,*,text=None,token=None,context=None):
        now=self.now()
        if text is not None:
            # New requests must postdate the immutable original claim despite
            # WhatsApp whole-second timestamps; wait at most one actual second.
            boundary=self.origin.verified_at.replace(microsecond=0)+timedelta(seconds=1)
            remaining=(boundary-now).total_seconds()
            if remaining>0:time.sleep(min(1.05,remaining+0.01))
            now=self.now()
        self.sequence+=1
        message=dict(id='wamid.change.pg.input.'+str(self.sequence),timestamp=str(int(now.timestamp())),
            **{'from':self.origin.patient_sender})
        if text is not None:message.update(type='text',text={'body':text})
        else:message.update(type='interactive',context={'id':context},interactive={'type':'button_reply',
            'button_reply':{'id':token,'title':'Synthetic native change input'}})
        raw=json.dumps({'object':'whatsapp_business_account','entry':[{'changes':[{'field':'messages',
            'value':{'messaging_product':'whatsapp','metadata':{'phone_number_id':self.origin.phone_id},
            'messages':[message]}}]}]}).encode()
        signature='sha256='+hmac.new(fresh.SECRET,raw,hashlib.sha256).hexdigest()
        event=inspect_incoming(raw,signature,app_secret=fresh.SECRET,digest_key=fresh.KEY,
            clinic_id=self.origin.clinic_id,phone_id=self.origin.phone_id,sender=self.origin.patient_sender,now=now)
        self.assertEqual(self.session_store.enqueue_raw(SESSION,raw=raw,signature=signature,
            event_digest=event['event_digest'])['status'],'ENQUEUED')
        return raw,signature,event

    def open_change(self,kind='CANCEL',*,change_id='change-disposable'):
        raw,signature,event=self.packet(text='cancelar' if kind=='CANCEL' else 'remarcar')
        opened=self.coordinator.receive(SESSION,raw,signature,change_id=change_id)
        self.assertEqual(opened['status'],'OPENED',opened)
        return opened['operation'],raw,signature

    def answer(self,operation,action):
        kind={'CANCEL_REVIEW':'cancel_review','OFFERED':'offer','PATIENT_REVIEW':'patient_review',
            'PROFESSIONAL_REVIEW':'professional_review'}[operation['phase']]
        plan=build_message(operation,kind,fresh.KEY,self.origin.patient_sender,
            presentation=fresh.presentation(self.now()))
        self.assertEqual(self.changes.plan_once(plan)['status'],'PLANNED')
        self.assertEqual(self.changes.claim_message(plan)['status'],'CLAIMED')
        provider='wamid.change.pg.prompt.'+str(operation['revision'])
        self.assertEqual(self.changes.finish_message(plan,'ACCEPTED',provider)['status'],'ACCEPTED')
        self.assertEqual(self.changes.claim_message(plan)['status'],'HELD')
        selected=next(item for item in plan.actions if item['action']==action)
        raw,signature,_=self.packet(token=selected['token'],context=provider)
        result=self.coordinator.receive(SESSION,raw,signature)
        self.assertEqual(result['status'],'TRANSITIONED',result)
        return result['operation']

    def ready(self,kind='CANCEL'):
        operation,_,_=self.open_change(kind)
        for action in (('CONFIRM',) if kind=='CANCEL' else ('SELECT','CONFIRM','APPROVE')):
            operation=self.answer(operation,action)
        self.assertEqual(operation['phase'],'READY')
        self.assertTrue(verify_change_evidence(self.changes,operation,app_secret=fresh.SECRET,
            digest_key=fresh.KEY,now=self.now()))
        return operation

    def test_request_creates_one_pending_projection_with_real_claim_fk_and_no_effect(self):
        self.assertIsNone(self.changes.current_verified(self.origin))
        operation,raw,signature=self.open_change()
        current=self.changes.current_verified(self.origin)
        self.assertEqual((current.revision,current.active,current.pending_change),(0,True,True))
        self.assertEqual(self.calendar.calls,0)
        repeated=self.coordinator.receive(SESSION,raw,signature,change_id=operation['intent']['change_id'])
        self.assertEqual(repeated['status'],'BOOKING_NOT_CHANGEABLE')
        self.assertEqual(self.sql('SELECT count(*) FROM nexus_v7_test.v8_change_operations'),[(1,)])
        self.assertEqual(self.changes.operations_for_session(SESSION),[operation])
        self.assertEqual(self.source_rows(),self.original)
        with self.assertRaises(self.psycopg.Error):
            self.sql('UPDATE nexus_v7_test.v8_booking_current SET pending_change_id=NULL WHERE session_id=%s',(SESSION,))
        with self.assertRaises(self.psycopg.Error):
            self.sql('UPDATE nexus_v7_test.v8_session_booking_claims SET status=%s WHERE session_id=%s',('UNKNOWN',SESSION))

    def test_reschedule_requires_new_complete_chain_and_updates_projection_without_reopening_create(self):
        operation=self.ready('RESCHEDULE');intent=write_intent(operation)
        self.assertEqual(self.coordinator.execute_ready(intent.change_id),{'status':'APPLIED'})
        self.assertEqual(self.coordinator.execute_ready(intent.change_id),{'status':'APPLIED'})
        self.assertEqual(self.calendar.calls,1)
        current=self.changes.current_verified(self.origin)
        self.assertEqual((current.revision,current.active,current.pending_change),(1,True,False))
        self.assertEqual((current.starts_at,current.ends_at),(intent.target_starts_at,intent.target_ends_at))
        self.assertEqual(current.source_change_id,intent.change_id)
        self.assertEqual(current.provider_intent_sha256,self.calendar.applied(intent).provider_fingerprint)
        self.assertEqual(self.source_rows(),self.original)
        disabled=PgBookingChangeStore(self.connect,current_authority=lambda:False,enabled=False,
            read_authority=lambda:True,app_secret=fresh.SECRET,digest_key=fresh.KEY)
        self.assertEqual(disabled.current_verified(self.origin),current)
        self.assertEqual(disabled.claim_once(operation,intent)['status'],'NOT_COMMITTED')
        with self.assertRaises(self.psycopg.Error):
            self.sql("UPDATE nexus_v7_test.v8_change_operations SET phase='READY',revision=revision+1 WHERE change_id=%s",(intent.change_id,))
        with self.assertRaises(self.psycopg.Error):
            self.sql('UPDATE nexus_v7_test.v8_booking_current SET starts_at=starts_at+interval \'1 hour\' WHERE session_id=%s',(SESSION,))
        # A new request supersedes any old APPLIED notice that was not yet
        # posted. Plan/claim/admission all consult the latest projection.
        completed=self.changes.snapshot(intent.change_id)
        stale_notice=build_message(completed,'applied',fresh.KEY,self.origin.patient_sender,
            presentation=fresh.presentation(self.now()))
        self.open_change('CANCEL',change_id='newer-cancel-request')
        self.assertEqual(self.changes.plan_once(stale_notice)['status'],'NOT_COMMITTED')
        self.assertEqual(self.changes.claim_message(stale_notice)['status'],'NOT_COMMITTED')
        self.assertFalse(self.changes.admit_message(stale_notice))
        self.assertEqual(self.source_rows(),self.original)

    def test_unknown_delete_stays_pending_and_no_404_or_second_claim_can_settle_it(self):
        operation=self.ready();intent=write_intent(operation);self.calendar.uncertain=True
        self.assertEqual(self.coordinator.execute_ready(intent.change_id),{'status':'UNKNOWN'})
        self.assertEqual(self.coordinator.execute_ready(intent.change_id),{'status':'UNKNOWN'})
        self.assertEqual(self.coordinator.reconcile(intent.change_id),{'status':'UNKNOWN_REQUIRES_REVIEW'})
        self.assertEqual(self.changes.finish_once(intent,self.calendar.applied(intent),reconciliation=True)['status'],'NOT_COMMITTED')
        self.assertEqual(self.changes.claim_once(operation,intent)['status'],'NOT_COMMITTED')
        self.assertEqual(self.calendar.calls,1)
        self.assertTrue(self.changes.current_verified(self.origin).pending_change)
        raw,signature,_=self.packet(text='remarcar')
        self.assertEqual(self.coordinator.receive(SESSION,raw,signature)['status'],'BOOKING_NOT_CHANGEABLE')
        self.assertEqual(self.source_rows(),self.original)
        with self.assertRaises(self.psycopg.Error):
            self.sql('DELETE FROM nexus_v7_test.v8_change_events WHERE change_id=%s',(intent.change_id,))
        with self.assertRaises(self.psycopg.Error):
            self.sql('UPDATE nexus_v7_test.v8_change_operations SET write_intent_sha256=%s,revision=revision+1 WHERE change_id=%s',('0'*64,intent.change_id))

    def test_unknown_patch_requires_fresh_exact_own_readback_and_never_repeats_patch(self):
        operation=self.ready('RESCHEDULE');intent=write_intent(operation);self.calendar.uncertain=True
        self.assertEqual(self.coordinator.execute_ready(intent.change_id),{'status':'UNKNOWN'})
        wrong=replace(self.calendar.applied(intent),operation_sha256='0'*64)
        self.assertEqual(self.changes.finish_once(intent,wrong,reconciliation=True)['status'],'NOT_COMMITTED')
        missing=replace(self.calendar.applied(intent),provider_fingerprint=None)
        self.assertEqual(self.changes.finish_once(intent,missing,reconciliation=True)['status'],'NOT_COMMITTED')
        redirected=replace(self.calendar.applied(intent),starts_at=intent.target_starts_at+timedelta(hours=1),
            ends_at=intent.target_ends_at+timedelta(hours=1))
        with self.assertRaises(self.psycopg.Error):
            self.sql("UPDATE nexus_v7_test.v8_change_operations SET phase='APPLIED',result_json=%s::jsonb,"
                'revision=revision+1 WHERE change_id=%s',(json.dumps(asdict(redirected),default=iso),intent.change_id))
        self.assertEqual(self.coordinator.reconcile(intent.change_id),{'status':'APPLIED'})
        self.assertEqual(self.calendar.calls,1)
        self.assertFalse(self.changes.current_verified(self.origin).pending_change)
        self.assertEqual(self.source_rows(),self.original)

    def test_runtime_sees_only_receipt_route_and_cannot_read_or_write_private_journals(self):
        operation=self.ready();intent=write_intent(operation)
        route=self.sql('SELECT provider_id,session_id,clinic_id,phone_id,recipient FROM '
            'nexus_v7_test.v8_change_receipt_routes',runtime=True)
        self.assertEqual(route,[('wamid.change.pg.prompt.0',SESSION,self.origin.clinic_id,self.origin.phone_id,self.origin.patient_sender)])
        for table in ('v8_booking_current','v8_change_operations','v8_change_inbox','v8_change_events','v8_change_outbox'):
            with self.subTest(table=table),self.assertRaises(self.psycopg.Error):
                self.sql('SELECT * FROM nexus_v7_test.'+table,runtime=True)
        with self.assertRaises(self.psycopg.Error):
            self.sql("UPDATE nexus_v7_test.v8_change_receipt_routes SET recipient='5511000000000'",runtime=True)
        with self.assertRaises(self.psycopg.Error):
            self.sql("UPDATE nexus_v7_test.v8_change_outbox SET state='PLANNED' WHERE change_id=%s",(intent.change_id,))
        with self.assertRaises(self.psycopg.Error):
            self.sql('UPDATE nexus_v7_test.v8_change_inbox SET raw=%s WHERE change_id=%s',(b'changed',intent.change_id))
        self.assertEqual(self.source_rows(),self.original)

    def test_lost_claim_commit_acknowledgement_does_not_repeat_provider_effect(self):
        operation=self.ready();intent=write_intent(operation)
        base=self.connect
        class CommitLost:
            def __init__(self):self.connection=base()
            def __getattr__(self,name):return getattr(self.connection,name)
            def commit(self):
                self.connection.commit()
                raise OSError('Synthetic lost commit acknowledgement')
        # Only the mutation transaction loses its acknowledgement. Evidence
        # replay uses a normal read-only connection and contains no commit.
        uncertain=PgBookingChangeStore(CommitLost,current_authority=lambda:True,enabled=True,
            app_secret=fresh.SECRET,digest_key=fresh.KEY)
        self.assertEqual(uncertain.claim_once(operation,intent)['status'],'COMMIT_UNKNOWN_NO_RETRY')
        self.assertEqual(self.changes.snapshot(intent.change_id)['phase'],'ATTEMPTED')
        self.assertEqual(self.coordinator.execute_ready(intent.change_id)['status'],'ATTEMPTED')
        self.assertEqual(self.calendar.calls,0)
        self.assertEqual(self.source_rows(),self.original)



class ScheduledRecoveryPgTests(BookingChangePgTests):
    """Additional infrastructure tests; the frozen six-case class stays intact."""
    def test_worker_reconciles_uncertain_reschedule_with_durable_cadence_and_schedules_notice(self):
        from unittest.mock import patch
        from scripts.v8_native_workflows import NativeWorkflows
        from scripts.v8_multi_worker import list_attendances
        operation=self.ready('RESCHEDULE')
        intent=write_intent(operation)
        self.calendar.uncertain=True
        self.assertEqual(self.coordinator.execute_ready(intent.change_id),{'status':'UNKNOWN'})
        native=NativeWorkflows(origin_loader=self.load_origin,change_coordinator=self.coordinator,
            change_store=self.changes,auth=lambda:True,read_auth=lambda:True,
            app_secret=fresh.SECRET,digest_key=fresh.KEY,clock=self.now,enabled=True)
        def tick():
            return native.tick_booking(SESSION)['results'][0]['status']
        with patch.object(self.calendar,'reconcile_change',return_value=ChangeOutcome('UNKNOWN')) as read:
            self.assertEqual(tick(),'UNKNOWN_REQUIRES_REVIEW')
            self.assertEqual(tick(),'WAIT_READBACK')
            self.assertEqual(read.call_count,1)
        # Advance only the journal timestamp in the disposable test fixture.
        with self.connect() as conn:
            self.assertEqual(conn.execute('SELECT current_database()').fetchone(),('v7_disposable',))
            conn.execute('SET LOCAL session_replication_role=replica')
            conn.execute("UPDATE nexus_v7_test.v8_change_events SET created_at=clock_timestamp()-interval '61 seconds' "
                         "WHERE change_id=%s AND event_kind='READBACK_ATTEMPT'",(intent.change_id,))
        self.assertEqual(tick(),'APPLIED')
        self.assertEqual(self.calendar.calls,1)
        self.assertEqual(self.sql("SELECT count(*) FROM nexus_v7_test.v8_change_events WHERE change_id=%s AND event_kind='READBACK_ATTEMPT'",
                                  (intent.change_id,)),[(2,)])
        self.assertFalse(self.changes.current_verified(self.origin).pending_change)
        self.assertIn(dict(kind='SESSION',id=SESSION),list_attendances(self.session_store,with_changes=True,
            scope=dict(clinic_id=self.origin.clinic_id,calendar_id=self.origin.calendar_id,phone_id=self.origin.phone_id)))
        self.assertEqual(self.source_rows(),self.original)
        print('V8_SCHEDULED_PATCH readback=2 throttled=1 writes=1 final_notice=pending')


if __name__=='__main__':unittest.main()
