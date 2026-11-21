"""Composition tests with signed synthetic packets, no provider or DB I/O."""
from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
import hashlib
import hmac
import json
import unittest

from scripts.v8_booking_changes import CurrentBooking,digest
from scripts.v8_booking_change_protocol import inspect_incoming
from scripts.v8_native_workflows import NativeWorkflows
from tests.test_v8_booking_changes import origin_fixture,signed,NOW,KEY,SECRET


class Store:
    def __init__(self):
        self.position=None;self.operations=[];self.pending=None;self.committed=True
        self.route=None;self.receipts=[];self.calls=0
    def current_verified(self,origin):self.calls+=1;return self.position
    def operations_for_session(self,session_id,*,limit=20):self.calls+=1;return self.operations[:limit]
    def pending_for_session(self,session_id):self.calls+=1;return self.pending
    def has_original_input(self,*args,**kwargs):self.calls+=1;return self.committed
    def receipt_route(self,*args,**kwargs):self.calls+=1;return self.route
    def record_receipt(self,origin,raw,signature):self.receipts.append((origin,raw,signature));return {'status':'RECORDED'}


class Coordinator:
    def __init__(self):self.inputs=[];self.ticks=[]
    def receive(self,session_id,raw,signature):self.inputs.append((session_id,raw,signature));return {'status':'OPENED'}
    def tick(self,change_id):self.ticks.append(change_id);return {'status':'ACCEPTED'}


class BriefingStore:
    def __init__(self):self.route=None;self.deliveries=[]
    def receipt_route(self,*args,**kwargs):return self.route
    def process_receipt(self,raw,signature,*,source_session_id,verify_status):
        self.deliveries.append((source_session_id,verify_status(raw,signature)))
        return 'DELIVERED'


class NativeWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.origin=origin_fixture();self.store=Store();self.coordinator=Coordinator();self.briefing=BriefingStore()
        self.snapshot={name:getattr(self.origin,name) for name in ('session_id','clinic_id','phone_id',
            'patient_sender','professional_sender')}
        self.auth=True;self.read=True
        self.workflows=NativeWorkflows(origin_loader=lambda _:self.origin,change_store=self.store,
            change_coordinator=self.coordinator,briefing_store=self.briefing,auth=lambda:self.auth,
            read_auth=lambda:self.read,app_secret=SECRET,digest_key=KEY,clock=lambda:NOW,enabled=True)

    def row(self,*,text=None,token=None):
        raw,signature=signed(self.origin,text=text,token=token,context='wamid.prompt' if token else None)
        event=inspect_incoming(raw,signature,app_secret=SECRET,digest_key=KEY,clinic_id=self.origin.clinic_id,
            phone_id=self.origin.phone_id,sender=self.origin.patient_sender,now=NOW)
        return dict(raw=raw,signature=signature,event_digest=event['event_digest'])

    def receipt(self,*,provider='wamid.native.receipt',state='delivered'):
        raw=json.dumps({'object':'whatsapp_business_account','entry':[{'changes':[{'field':'messages',
            'value':{'messaging_product':'whatsapp','metadata':{'phone_number_id':self.origin.phone_id},
                'statuses':[{'id':provider,'recipient_id':self.origin.patient_sender,'status':state,
                    'timestamp':str(int(NOW.timestamp()))}]}}]}]}).encode()
        signature='sha256='+hmac.new(SECRET,raw,hashlib.sha256).hexdigest()
        event=inspect_incoming(raw,signature,app_secret=SECRET,digest_key=KEY,clinic_id=self.origin.clinic_id,
            phone_id=self.origin.phone_id,sender=self.origin.patient_sender,now=NOW)
        return dict(raw=raw,signature=signature,event_digest=event['event_digest'])

    def current(self,*,revision=0,pending=False,active=True):
        return CurrentBooking(self.origin.origin_sha256,self.origin.session_id,self.origin.booking_id,
            revision,self.origin.calendar_id,self.origin.event_id,'"v1"',self.origin.starts_at,self.origin.ends_at,
            active,pending,digest({'unstable':pending}),None if revision==0 else 'change-own','a'*64)

    def test_disabled_and_read_disabled_never_touch_dependencies(self):
        class Bomb:
            def __call__(self,*args,**kwargs):raise AssertionError('Unexpected disabled call')
            def __getattr__(self,name):raise AssertionError('Unexpected disabled port')
        disabled=NativeWorkflows(origin_loader=Bomb(),change_store=Bomb(),change_coordinator=Bomb(),
            auth=Bomb(),read_auth=Bomb(),app_secret=b'',digest_key=b'')
        self.assertIsNone(disabled.intercept({},{}));self.assertIsNone(disabled.position(self.origin))
        self.assertIsNone(disabled.status_notice(self.origin))
        self.assertEqual(disabled.tick_booking('s'),{'status':'DISABLED'})
        self.read=False
        self.assertIsNone(self.workflows.intercept(self.snapshot,self.row(text='cancelar')))
        self.assertIsNone(self.workflows.position(self.origin))
        self.assertEqual(self.store.calls,0)

    def test_legacy_tokens_queries_and_unowned_receipts_remain_original_worker(self):
        for row in (self.row(token='NXS8S.'+'a'*64),self.row(text='status'),self.row(text='oi'),self.receipt()):
            self.assertIsNone(self.workflows.intercept(self.snapshot,row))
        self.assertEqual(self.coordinator.inputs,[])
        self.assertEqual(self.store.receipts,[]);self.assertEqual(self.briefing.deliveries,[])

    def test_new_inputs_need_matching_digest_and_original_committed_bytes(self):
        row=self.row(text='cancelar')
        self.assertIsNone(self.workflows.intercept(self.snapshot,dict(row,event_digest='0'*64)))
        self.assertIsNone(self.workflows.intercept(self.snapshot,dict(row,signature='sha256='+'0'*64)))
        self.store.committed=False
        self.assertEqual(self.workflows.intercept(self.snapshot,row)['status'],'ORIGINAL_INBOX_REQUIRED')
        self.assertEqual(self.coordinator.inputs,[])
        self.store.committed=True
        result=self.workflows.intercept(self.snapshot,row)
        self.assertEqual((result['kind'],result['status']),('NATIVE_CHANGE','OPENED'))
        self.assertEqual(len(self.coordinator.inputs),1)

    def test_native_token_never_falls_into_legacy_on_flag_off_or_storage_failure(self):
        self.auth=False
        row=self.row(token='NXS8C.'+'a'*64)
        self.assertEqual(self.workflows.intercept(self.snapshot,row)['status'],'DISABLED')
        self.assertEqual(self.coordinator.inputs,[])
        self.auth=True
        def unavailable(*args,**kwargs):raise OSError('Synthetic DB unavailable')
        self.store.has_original_input=unavailable
        self.assertEqual(self.workflows.intercept(self.snapshot,row)['status'],'NATIVE_INPUT_UNAVAILABLE')

    def test_baseline_position_stays_identical_after_nonapplied_request_but_pending_blocks(self):
        original=self.workflows.position(self.origin)
        self.assertEqual((original.booking_revision,original.etag,original.provider_intent_sha256),(0,None,None))
        self.store.position=self.current(pending=True)
        pending=self.workflows.position(self.origin)
        self.assertEqual(pending.state_sha256,original.state_sha256);self.assertTrue(pending.pending_change)
        self.assertEqual(self.workflows.status_notice(self.origin)['state'],'PENDING_CHANGE')
        self.store.position=self.current(pending=False)
        self.assertEqual(self.workflows.position(self.origin),original)
        self.store.position=None;self.store.operations=[{'phase':'APPLIED'}]
        self.assertIsNone(self.workflows.position(self.origin))

    def test_applied_status_remains_visible_when_new_actions_off_and_contains_no_private_ids(self):
        self.auth=False;self.store.position=self.current(revision=1,active=False)
        notice=self.workflows.status_notice(self.origin)
        self.assertEqual(notice['state'],'CANCELLED');self.assertEqual(notice['booking_revision'],1)
        self.assertEqual(set(notice),{'version','origin_sha256','booking_revision','state','starts_at','ends_at','state_sha256'})
        self.assertEqual(self.workflows.tick_booking(self.origin.session_id),{'status':'DISABLED'})
        self.store.position=replace(self.current(revision=1),starts_at=self.origin.starts_at+timedelta(hours=1),
            ends_at=self.origin.ends_at+timedelta(hours=1),etag='"v2"',provider_intent_sha256='b'*64)
        updated=self.workflows.status_notice(self.origin)
        self.assertEqual(updated['state'],'ACTIVE');self.assertNotEqual(updated['state_sha256'],notice['state_sha256'])

    def test_only_owned_exact_status_is_recorded_and_new_action_flag_does_not_erase_receipts(self):
        self.auth=False;self.store.route=self.origin.session_id
        row=self.receipt()
        self.assertEqual(self.workflows.intercept(self.snapshot,row)['kind'],'CHANGE_RECEIPT')
        self.assertEqual(len(self.store.receipts),1)
        self.store.route=None;self.briefing.route=self.origin.session_id
        result=self.workflows.intercept(self.snapshot,row)
        self.assertEqual((result['kind'],result['status']),('BRIEFING_RECEIPT','DELIVERED'))
        session,delivery=self.briefing.deliveries[0]
        self.assertEqual((session,delivery.state,delivery.event_digest),(self.origin.session_id,'delivered',row['event_digest']))
        self.store.route=self.origin.session_id
        self.assertEqual(self.workflows.intercept(self.snapshot,row)['status'],'NATIVE_RECEIPT_ROUTE_CONFLICT')
        self.assertEqual(len(self.store.receipts),1)
        self.store.route=None;self.briefing.route='different-session'
        self.assertEqual(self.workflows.intercept(self.snapshot,row)['status'],'NATIVE_RECEIPT_ROUTE_CONFLICT')

    def test_tick_dispatches_ready_and_notices_but_never_retries_unknown_mutations(self):
        def operation(change_id,phase,revision):
            return dict(intent=dict(change_id=change_id,session_id=self.origin.session_id,
                origin_sha256=self.origin.origin_sha256,booking_id=self.origin.booking_id,
                booking_revision=revision),phase=phase)
        latest=operation('latest','READY',1)
        self.store.operations=[latest,operation('old-applied','APPLIED',0),operation('old-expired','EXPIRED',0)]
        self.store.position=replace(self.current(revision=1,pending=True),source_change_id='old-applied')
        self.store.pending=latest
        result=self.workflows.tick_booking(self.origin.session_id)
        self.assertEqual(result['status'],'TICKED')
        self.assertEqual(self.coordinator.ticks,['latest'])
        for phase in ('UNKNOWN','ATTEMPTED'):
            latest['phase']=phase
            result=self.workflows.tick_booking(self.origin.session_id)
            self.assertEqual(result['results'][0]['status'],'UNKNOWN_REQUIRES_REVIEW')
        self.assertEqual(self.coordinator.ticks,['latest'])
        latest['phase']='APPLIED';self.store.pending=None
        self.store.position=replace(self.current(revision=2),source_change_id='latest')
        result=self.workflows.tick_booking(self.origin.session_id)
        self.assertEqual(result['results'][0]['status'],'ACCEPTED')
        self.assertEqual(self.coordinator.ticks,['latest','latest'])
        # A final notice must prove it is the current applied source.
        self.store.position=replace(self.store.position,source_change_id='other')
        self.assertEqual(self.workflows.tick_booking(self.origin.session_id)['status'],'CURRENT_OPERATION_UNVERIFIED')
        self.assertEqual(self.coordinator.ticks,['latest','latest'])


if __name__=='__main__':unittest.main()
