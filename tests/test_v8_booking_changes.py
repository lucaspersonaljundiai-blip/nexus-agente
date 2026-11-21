"""New signed change episodes and failure recovery. All provider ports are synthetic."""
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
import hashlib
import hmac
import json
import unittest

from scripts.v8_booking_origin import load_booking_origin
from scripts.v8_booking_changes import (CalendarObservation,ChangeCoordinator,ChangeOutcome,
    ChangePolicy,PROTECTED_SESSION,new_operation,transition,write_intent,valid_outcome,digest,iso)
from scripts.v8_booking_change_protocol import (build_message,inspect_incoming,verify_reply,verify_change_evidence)
from scripts.v8_session_image import IMAGE_SHA
from tests.test_v8_booking_origin import historical_fixture,KEY,SECRET,at

NOW=at(3600)


def origin_fixture():
    store,_=historical_fixture()
    origin=load_booking_origin(store,'v8s-origin-unit-test',app_secret=SECRET,digest_key=KEY,now=NOW,enabled=True)
    assert origin is not None
    return origin


def signed(origin,*,text=None,token=None,provider='wamid.change.request',context=None,when=NOW,sender=None):
    message=dict(id=provider,timestamp=str(int(when.timestamp())),**{'from':sender or origin.patient_sender})
    if token is None:message.update(type='text',text={'body':text})
    else:message.update(type='interactive',context={'id':context},interactive={'type':'button_reply',
        'button_reply':{'id':token,'title':'Untrusted fixture title'}})
    raw=json.dumps({'object':'whatsapp_business_account','entry':[{'changes':[{'field':'messages','value':{
        'messaging_product':'whatsapp','metadata':{'phone_number_id':origin.phone_id},'messages':[message]}}]}]}).encode()
    signature='sha256='+hmac.new(SECRET,raw,hashlib.sha256).hexdigest()
    return raw,signature


def inspect(origin,raw,signature,now=NOW,sender=None):
    return inspect_incoming(raw,signature,app_secret=SECRET,digest_key=KEY,clinic_id=origin.clinic_id,
        phone_id=origin.phone_id,sender=sender or origin.patient_sender,now=now)


def presentation():
    return dict(version=1,asset_sha256=IMAGE_SHA,media_id='123456789012345',expires_at=iso(NOW+timedelta(days=1)))


def fixture(kind='CANCEL'):
    origin=origin_fixture();raw,signature=signed(origin,text='cancelar' if kind=='CANCEL' else 'remarcar')
    event=inspect(origin,raw,signature)
    proof=CalendarObservation(origin.origin_sha256,origin.calendar_id,origin.event_id,'"v1"',
        origin.starts_at,origin.ends_at,NOW,True,'a'*64)
    options=[dict(slot_id='new-'+str(i),start=iso(at(10800+1800*i)),end=iso(at(12600+1800*i))) for i in range(3)]
    policy=ChangePolicy(frozenset((origin.session_id,)),True)
    operation=new_operation(origin,None,proof,event,change_id='change-fixture-'+kind.lower(),policy=policy,options=options,now=NOW)
    return origin,operation,raw,signature,proof,options,policy


class MemoryStore:
    def __init__(self,operation,raw,signature):
        self.operation=deepcopy(operation);self.rows=[];self.transitions=[];self.claims=0;self.results=[]
        self.inputs=[dict(event_digest=operation['intent']['request_event_digest'],raw=raw,signature=signature)]
    @contextmanager
    def booking_lock(self,key):yield True
    def snapshot(self,key):return deepcopy(self.operation)
    def evidence(self,key):return dict(inbox=deepcopy(self.inputs),events=deepcopy(self.transitions),messages=deepcopy(self.rows))
    def messages(self,key):return deepcopy(self.rows)
    def accept(self,origin,action,when):
        current=deepcopy(self.operation)
        kind={'CANCEL_REVIEW':'cancel_review','OFFERED':'offer','PATIENT_REVIEW':'patient_review',
              'PROFESSIONAL_REVIEW':'professional_review'}[current['phase']]
        recipient=origin.professional_sender if kind=='professional_review' else origin.patient_sender
        message=build_message(current,kind,KEY,recipient,presentation=presentation())
        provider='wamid.change.prompt'+str(len(self.rows))
        row=dict(message.as_dict(),phase=current['phase'],state='ACCEPTED',provider_id=provider,
            attempted_at=when-timedelta(seconds=2),operation_revision=current['revision'])
        self.rows.append(row)
        choice=next(x for x in message.actions if x['action']==action)
        raw,signature=signed(origin,token=choice['token'],context=provider,
            provider='wamid.change.action'+str(len(self.inputs)),when=when,sender=recipient)
        verified=verify_reply(current,self.rows,raw,signature,app_secret=SECRET,digest_key=KEY,now=when)
        changed=transition(current,verified,now=when)
        self.inputs.append(dict(event_digest=verified['event_digest'],raw=raw,signature=signature))
        self.transitions.append(dict(event_digest=verified['event_digest'],before=current,after=changed))
        self.operation=dict(intent=current['intent'],revision=current['revision']+1,**changed)
        return verified
    def claim_once(self,current,intent):
        assert current==self.operation and self.operation['phase']=='READY'
        self.claims+=1;self.operation['phase']='ATTEMPTED';self.operation['revision']+=1
        return {'status':'CLAIMED'}
    def admit_claim(self,intent):return self.operation['phase']=='ATTEMPTED'
    def finish_once(self,intent,outcome,reconciliation=False):
        self.operation['phase']=outcome.state;self.operation['revision']+=1;self.results.append(outcome)
        return {'status':outcome.state}


class BookingChangeTests(unittest.TestCase):
    def setup_ready(self,kind='CANCEL'):
        origin,operation,raw,signature,*_=fixture(kind)
        store=MemoryStore(operation,raw,signature)
        for index,action in enumerate(('CONFIRM',) if kind=='CANCEL' else ('SELECT','CONFIRM','APPROVE')):
            store.accept(origin,action,NOW+timedelta(seconds=10*(index+1)))
        return origin,store

    def test_request_never_is_calendar_authority_and_protected_booking_is_readonly(self):
        origin,operation,raw,signature,proof,options,policy=fixture()
        self.assertEqual(operation['phase'],'CANCEL_REVIEW')
        with self.assertRaises(PermissionError):write_intent(operation)
        protected=replace(origin,session_id=PROTECTED_SESSION)
        self.assertFalse(ChangePolicy(frozenset((PROTECTED_SESSION,)),True).permits(protected))
        stale=replace(proof,observed_at=NOW-timedelta(seconds=6))
        with self.assertRaises(PermissionError):
            new_operation(origin,None,stale,inspect(origin,raw,signature),change_id='stale',policy=policy,now=NOW)

    def test_cancel_requires_one_distinct_signed_confirmation_from_accepted_prompt(self):
        origin,store=self.setup_ready()
        self.assertEqual(store.operation['phase'],'READY')
        self.assertTrue(verify_change_evidence(store,store.operation,app_secret=SECRET,digest_key=KEY,now=NOW+timedelta(seconds=30)))
        decision=write_intent(store.operation)
        self.assertEqual(decision.booking_id,origin.run_id+':'+origin.operation_ref)
        self.assertEqual(decision.kind,'CANCEL');self.assertIsNone(decision.target_starts_at)
        self.assertNotIn(store.operation['state']['confirmation_event_digest'],store.operation['intent']['original_proof_digests'])
        store.rows[0]['state']='UNKNOWN'
        self.assertFalse(verify_change_evidence(store,store.operation,app_secret=SECRET,digest_key=KEY,now=NOW+timedelta(seconds=30)))

    def test_reschedule_three_independent_new_actions_and_no_old_approval_reuse(self):
        origin,store=self.setup_ready('RESCHEDULE')
        self.assertTrue(verify_change_evidence(store,store.operation,app_secret=SECRET,digest_key=KEY,now=NOW+timedelta(seconds=40)))
        intent=write_intent(store.operation)
        self.assertEqual((intent.target_starts_at,intent.target_ends_at),(at(10800),at(12600)))
        self.assertEqual(len(store.inputs),4)
        store.operation['state']['professional_event_digest']=origin.professional_event_digest
        with self.assertRaises(PermissionError):write_intent(store.operation)
        self.assertFalse(verify_change_evidence(store,store.operation,app_secret=SECRET,digest_key=KEY,now=NOW+timedelta(seconds=40)))

    def test_evidence_replay_rejects_each_changed_raw_prompt_timestamp_and_transition(self):
        for mutation in ('raw','signature','context','before','after','recipient'):
            with self.subTest(mutation=mutation):
                origin,store=self.setup_ready('RESCHEDULE')
                if mutation=='raw':store.inputs[-1]['raw']+=b' '
                elif mutation=='signature':store.inputs[-1]['signature']='sha256='+'0'*64
                elif mutation=='context':store.rows[-1]['provider_id']='wamid.foreign'
                elif mutation=='before':store.transitions[-1]['before']['state']['professional_last_user_at']=iso(NOW)
                elif mutation=='after':store.transitions[-1]['after']['state']['selected_slot']='new-2'
                else:store.rows[-1]['payload']['to']='5511000000000'
                self.assertFalse(verify_change_evidence(store,store.operation,app_secret=SECRET,digest_key=KEY,now=NOW+timedelta(seconds=40)))

    def test_abort_and_professional_rejection_leave_no_write_intent(self):
        for kind,actions in (('CANCEL',['ABORT']),('RESCHEDULE',['SELECT','CONFIRM','REJECT'])):
            origin,op,raw,sig,*_=fixture(kind);store=MemoryStore(op,raw,sig)
            for i,action in enumerate(actions):store.accept(origin,action,NOW+timedelta(seconds=10*(i+1)))
            self.assertIn(store.operation['phase'],('ABORTED','REJECTED'))
            with self.assertRaises(PermissionError):write_intent(store.operation)

    def test_distinct_professional_has_separate_recipient_action_and_own_window(self):
        origin,_,raw,signature,proof,options,_=fixture('RESCHEDULE')
        origin=replace(origin,professional_sender='5511987654321')
        policy=ChangePolicy(frozenset((origin.session_id,)),False)
        operation=new_operation(origin,None,proof,inspect(origin,raw,signature),change_id='distinct-professional',
            policy=policy,options=options,now=NOW)
        store=MemoryStore(operation,raw,signature)
        store.accept(origin,'SELECT',NOW+timedelta(seconds=10))
        store.accept(origin,'CONFIRM',NOW+timedelta(seconds=20))
        self.assertEqual(store.operation['state']['professional_last_user_at'],iso(origin.professional_event_at))
        store.accept(origin,'APPROVE',NOW+timedelta(seconds=30))
        self.assertEqual(store.rows[-1]['payload']['to'],origin.professional_sender)
        self.assertTrue(verify_change_evidence(store,store.operation,app_secret=SECRET,digest_key=KEY,
            now=NOW+timedelta(seconds=40)))
        # A patient-signed packet carrying the professional button is rejected.
        before=store.transitions[-1]['before'];button=store.rows[-1]['actions'][0]
        wrong,wrong_signature=signed(origin,token=button['token'],context=store.rows[-1]['provider_id'],
            provider='wamid.wrong.recipient',when=NOW+timedelta(seconds=31),sender=origin.patient_sender)
        with self.assertRaises(PermissionError):
            verify_reply(before,store.rows,wrong,wrong_signature,app_secret=SECRET,digest_key=KEY,
                now=NOW+timedelta(seconds=40))

    def test_same_phone_fresh_request_opens_window_without_reusing_historical_approval(self):
        origin,_,raw,signature,proof,options,policy=fixture('RESCHEDULE')
        origin=replace(origin,professional_event_at=NOW-timedelta(days=2),verified_at=NOW-timedelta(days=2)+timedelta(seconds=30))
        operation=new_operation(origin,None,proof,inspect(origin,raw,signature),change_id='fresh-window',
            policy=policy,options=options,now=NOW)
        store=MemoryStore(operation,raw,signature)
        self.assertEqual(operation['state']['professional_last_user_at'],iso(NOW))
        store.accept(origin,'SELECT',NOW+timedelta(seconds=10))
        store.accept(origin,'CONFIRM',NOW+timedelta(seconds=20))
        with self.assertRaises(PermissionError):write_intent(store.operation)
        store.accept(origin,'APPROVE',NOW+timedelta(seconds=30))
        self.assertNotEqual(store.operation['state']['professional_event_digest'],origin.professional_event_digest)
        self.assertTrue(verify_change_evidence(store,store.operation,app_secret=SECRET,digest_key=KEY,
            now=NOW+timedelta(seconds=40)))

    def test_disabled_coordinator_never_touches_any_port(self):
        class Bomb:
            def __getattr__(self,name):raise AssertionError('Unexpected disabled access')
        coordinator=ChangeCoordinator(store=Bomb(),origin_loader=Bomb(),policy=Bomb(),calendar=Bomb(),
            app_secret=b'',digest_key=b'',current_authority=Bomb(),enabled=False)
        for method,args in (('open_request',('s',b'', '')),('apply_input',('c',b'','')),('execute_ready',('c',)),
                ('reconcile',('c',)),('dispatch_prompt',('c',)),('receive',('s',b'','')),('tick',('c',))):
            kw={'change_id':'c'} if method=='open_request' else {}
            self.assertEqual(getattr(coordinator,method)(*args,**kw),{'status':'DISABLED'})

    def coordinator(self,origin,store,calendar):
        return ChangeCoordinator(store=store,origin_loader=lambda _:origin,policy=ChangePolicy(frozenset((origin.session_id,)),True),
            calendar=calendar,app_secret=SECRET,digest_key=KEY,current_authority=lambda:True,enabled=True,
            clock=lambda:NOW+timedelta(seconds=40))

    def test_unknown_delete_never_retries_or_treats_404_as_own_success(self):
        origin,store=self.setup_ready()
        class Calendar:
            calls=0
            def execute_change(self,origin,intent,*,admission):
                assert admission(intent);self.calls+=1;raise TimeoutError('synthetic uncertain DELETE')
            def reconcile_change(self,*args):raise AssertionError('DELETE reconciliation cannot resolve by404')
        calendar=Calendar();coordinator=self.coordinator(origin,store,calendar)
        self.assertEqual(coordinator.execute_ready(store.operation['intent']['change_id']),{'status':'UNKNOWN'})
        self.assertEqual(coordinator.execute_ready(store.operation['intent']['change_id']),{'status':'UNKNOWN'})
        self.assertEqual(coordinator.reconcile(store.operation['intent']['change_id']),{'status':'UNKNOWN_REQUIRES_REVIEW'})
        self.assertEqual((calendar.calls,store.claims),(1,1))

    def test_unknown_patch_needs_fresh_exact_own_fingerprint_and_never_new_patch(self):
        origin,store=self.setup_ready('RESCHEDULE')
        class Calendar:
            calls=0; fingerprint=False
            def execute_change(self,origin,intent,*,admission):
                assert admission(intent);self.calls+=1;return ChangeOutcome('UNKNOWN')
            def reconcile_change(self,origin,intent):
                return ChangeOutcome('APPLIED',intent.event_id,'"v2"',intent.target_starts_at,intent.target_ends_at,
                    intent.intent_sha256 if self.fingerprint else '0'*64,NOW+timedelta(seconds=40),'b'*64)
        calendar=Calendar();coordinator=self.coordinator(origin,store,calendar);key=store.operation['intent']['change_id']
        self.assertEqual(coordinator.execute_ready(key)['status'],'UNKNOWN')
        self.assertEqual(coordinator.reconcile(key)['status'],'UNKNOWN_REQUIRES_REVIEW')
        calendar.fingerprint=True
        self.assertEqual(coordinator.reconcile(key)['status'],'APPLIED')
        self.assertEqual(calendar.calls,1)

    def test_outcome_cannot_redirect_event_interval_or_decision(self):
        _,store=self.setup_ready('RESCHEDULE');intent=write_intent(store.operation)
        valid=ChangeOutcome('APPLIED',intent.event_id,'"v2"',intent.target_starts_at,intent.target_ends_at,
            intent.intent_sha256,NOW,'b'*64)
        self.assertTrue(valid_outcome(intent,valid,now=NOW))
        for changes in ({'event_id':'another'}, {'operation_sha256':'0'*64},{'provider_fingerprint':None},
                {'starts_at':intent.target_starts_at+timedelta(minutes=30)}, {'observed_at':NOW-timedelta(seconds=6)}):
            self.assertFalse(valid_outcome(intent,replace(valid,**changes),now=NOW))

    def test_dispatch_holds_booking_lock_until_receipt_and_rejects_superseded_notice(self):
        origin,operation,raw,signature,*_=fixture()
        class Outbox(MemoryStore):
            held=False;superseded=False;posts=0
            @contextmanager
            def booking_lock(self,key):
                assert key==origin.booking_id and not self.held
                self.held=True
                try:yield True
                finally:self.held=False
            def plan_once(self,message):
                assert self.held
                return {'status':'NOT_COMMITTED' if self.superseded else 'PLANNED'}
            def claim_message(self,message):
                assert self.held;return {'status':'CLAIMED'}
            def admit_message(self,message):return self.held and not self.superseded
            def finish_message(self,message,state,provider=None):
                assert self.held
                self.rows.append(dict(message.as_dict(),phase=message.operation['phase'],state=state))
                return {'status':state}
        store=Outbox(operation,raw,signature)
        store.accept(origin,'CONFIRM',NOW+timedelta(seconds=10))
        store.operation['phase']='APPLIED';store.operation['revision']+=2
        class Image:
            def resolve(self):
                assert store.held;return presentation()
        def sender(message,*,not_after,before_post):
            assert store.held and before_post();store.posts+=1
            return {'state':'ACCEPTED','provider_id':'wamid.current.final'}
        coordinator=self.coordinator(origin,store,object())
        coordinator.image_authority=Image();coordinator.sender=sender
        store.superseded=True
        self.assertEqual(coordinator.dispatch_prompt(operation['intent']['change_id'])['status'],'NOT_COMMITTED')
        self.assertEqual(store.posts,0);self.assertFalse(store.held)
        store.superseded=False
        self.assertEqual(coordinator.dispatch_prompt(operation['intent']['change_id'])['status'],'ACCEPTED')
        self.assertEqual(coordinator.dispatch_prompt(operation['intent']['change_id'])['status'],'ACCEPTED')
        self.assertEqual(store.posts,1);self.assertFalse(store.held)


if __name__=='__main__':unittest.main()
