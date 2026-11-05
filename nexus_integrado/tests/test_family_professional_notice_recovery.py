"""Restricted notice recovery: real proof/projection, scripted transactional rows.

No providers or PostgreSQL here. The local supervisor PG runner covers the
signed WSGI/queue/sender boundary; this suite exercises revoked proof and races.
"""
import hashlib
import hmac
import json
import os
import unittest
from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
from threading import Lock
from types import SimpleNamespace as NS
from unittest.mock import patch

import test_family_cancel_integration_pg as fixture
import test_family_ephemeral_recipient as signed
from nexus_adaptacao import family_professional_notice as notice
from nexus_adaptacao import family_pilot_pg as pilot
from nexus_adaptacao import operator_whatsapp_send as operator
from nexus_adaptacao.family_calendar_write_pg import _CONFIRMATION, _encode
from nexus_adaptacao.family_ephemeral_recipient import EphemeralRecipientHandoff


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        f=fixture.Tests('runTest');f.setUp();self.addCleanup(f.doCleanups);self.f=f
        key=b'k'*32;clinic='clinic'
        self.raw=signed.Tests.make_raw(self,'wamid.recover.notice','NXS1.'+'a'*64)
        event=pilot._parse(self.raw,phone_id=signed.PHONE)
        f.contact=pilot._digest(key,'family_contact',clinic,event['sender'])
        source=pilot._digest(key,'family_pilot_event',clinic,event['kind'],event['provider_id'],'')
        self.offer=dict(v=1,clinic=clinic,contact=f.contact,id='A'*32,
            created=(f.now-timedelta(seconds=1)).isoformat(),expires=(f.now+timedelta(seconds=59)).isoformat(),
            ttl_seconds=60,options=[['slot','Ficticio']])
        f.offer=fixture.m._json(self.offer)
        f.binding=replace(f.binding,contact_digest=f.contact,source_event_digest=source,offer_sha256=fixture.m._sha(f.offer))
        data=json.loads(f.origin['confirmation_json']);data.update(patient_ref=f.contact,confirmation_ref=source)
        f.origin.update(confirmation_json=fixture.m._json(data),confirmation_ref=source)
        f.ref=replace(f.ref,confirmation_ref=source,confirmation_sha256=fixture.m._sha(f.origin['confirmation_json']))
        f.book['origin_claim_reference']=fixture.hook._canonical(f.ref)
        self.button=pilot._offer_code(self.offer,'slot','confirm',key)
        self.raw=signed.Tests.make_raw(self,'wamid.recover.notice',self.button)
        self.signature='sha256='+hmac.new(signed.SECRET,self.raw,hashlib.sha256).hexdigest()
        f.engine.run_window_required=True
        f.window=(f.now-timedelta(minutes=1),f.now+timedelta(seconds=7140),7200,'run-one')
        f.history={'run-one':f.window[:3]};f.recorded=f.now
        f.delivery='accepted';f.reply=_CONFIRMATION;f.payload=None;f.reply_ref=True;f.journal='applied'
        self.env={'NEXUS_BOOKING_PROFESSIONAL_NOTICE_RECOVERY_ENABLED':'1',
            'NEXUS_BOOKING_PROFESSIONAL_NOTICE_ENABLED':'1','NEXUS_OPERATOR_WHATSAPP_ENABLED':'1',
            'NEXUS_OPERATOR_WHATSAPP_ALLOWED_TO':'5511900000009',
            'NEXUS_OPERATOR_WHATSAPP_TOKEN_SHA256':hashlib.sha256(b'fixture-operator').hexdigest(),
            'NEXUS_META_TEST_CLINIC_ID':clinic,'NEXUS_META_TEST_PHONE_NUMBER_ID':signed.PHONE,
            'NEXUS_META_EVENT_DIGEST_KEY':key.decode(),'NEXUS_META_ACCESS_TOKEN':'fixture-'+'x'*32,
            'NEXUS_META_GRAPH_VERSION':'v24.0','NEXUS_META_POSTGRES_DSN':'postgresql://fixture',
            'NEXUS_META_CLINIC_PHONE_IDS_JSON':json.dumps({clinic:signed.PHONE}),
            'NEXUS_FAMILY_SEND_ALLOWED_ROLE':'PAI'}
        self.args=dict(raw=self.raw,clinic_id=clinic,digest_key=key,phone_id=signed.PHONE,
            signature=self.signature,app_secret=signed.SECRET,routes={clinic:signed.PHONE},send_env=self.env)
        h=object.__new__(EphemeralRecipientHandoff);self.h=h
        h._pid=os.getpid();h._lock=Lock();h._entry=None;h._can_execute=lambda:True;h._clock=lambda:f.now
        self.timers=[]
        def schedule(deadline,callback):
            timer=signed.Timer(callback);self.timers.append(timer);return timer
        h._schedule=schedule
        self.worker=NS(_provider=f.engine.provider,
            _authority=NS(_binding=('operator',clinic),_context=NS(expires_at=f.now+timedelta(hours=1))),
            _composition=NS(_cancel=f.engine,_adapter=NS(_candidate=f.engine.factory)),
            run_once=lambda **kwargs:self.fail('Calendar worker is forbidden'))
        h._worker=self.worker
        original_ready=f.engine.factory.check_ready
        self.credential=NS(expires_at=f.now+timedelta(hours=1))
        def ready(**kwargs):
            policy,_=original_ready(**kwargs)
            return policy,self.credential
        p=patch.object(f.engine.factory,'check_ready',side_effect=ready)
        p.start();self.addCleanup(p.stop)
        original=fixture.Cursor.execute
        def execute(cur,sql,args=()):
            o=cur.owner
            if sql.startswith('SELECT j.binding_json') and 'e.recorded_at' in sql:
                cur.calls.append((sql,args));o.sql.append(sql);cur.result=None
                if o.reply_ref and args==(clinic,source,o.contact):
                    cur.result=(_encode(o.binding),o.journal,o.binding.intent.event_id,o.etag,o.offer,
                        o.delivery,o.reply,o.payload,o.role,o.consent,o.binding.intent.operation_id,o.recorded)
            elif sql.startswith('SELECT opens_at,closes_at,duration_seconds,active_run_id'):
                cur.calls.append((sql,args));o.sql.append(sql);cur.result=o.window
            elif sql.startswith('SELECT opens_at,closes_at,duration_seconds FROM nexus_family_pilot_window_history'):
                cur.calls.append((sql,args));o.sql.append(sql);cur.result=o.history.get(args[1])
            elif sql.startswith('SELECT recorded_at FROM nexus_family_pilot_events'):
                cur.calls.append((sql,args));o.sql.append(sql);cur.result=(o.recorded,)
            else:original(cur,sql,args)
        p=patch.object(fixture.Cursor,'execute',execute);p.start();self.addCleanup(p.stop)
        self.notice_state='not_attempted';self.http=[]
        p=patch.object(operator,'status',lambda *args:{'state':self.notice_state})
        p.start();self.addCleanup(p.stop)

    def recover(self,**changes):return self.h.recover_professional_notice(**(self.args|changes))

    def bridge(self,env,**kwargs):
        # Sender internals are already independently tested. Exercise both
        # callback phases here; PG supervisor test uses the actual durable claim.
        self.assertTrue(kwargs['current_authority']())
        self.notice_state='attempted'
        self.assertTrue(kwargs['current_authority']())
        self.http.append(kwargs['operation_id']);self.notice_state='accepted'
        return dict(state='accepted',external_attempts_this_call=1)

    def dispatch(self):
        task,cleanup=self.h.queue_task(send_env=self.env)
        with patch.object(notice,'notify_applied_booking',side_effect=self.bridge), \
                patch('nexus_adaptacao.family_pilot_send_once.send_prepared_reply_once',side_effect=AssertionError('No patient resend')):
            return task()

    def test_live_proof_uses_existing_queue_without_worker_or_patient_sender(self):
        before=deepcopy((self.f.origin,self.f.book,self.f.op,self.f.applied))
        self.recover();self.assertEqual(self.http,[]);self.assertIsNone(self.h._entry['sender'])
        self.assertFalse(self.h.permits_write())
        self.assertEqual(self.dispatch()['state'],'accepted');self.assertEqual(len(self.http),1)
        self.assertIsNone(self.h._entry);self.assertTrue(self.timers[-1].cancelled)
        self.assertEqual(before,(self.f.origin,self.f.book,self.f.op,self.f.applied))
        with self.assertRaises(PermissionError):self.recover()

    def test_flags_literal_opt_in_and_original_signature_required(self):
        for flag in ('NEXUS_BOOKING_PROFESSIONAL_NOTICE_RECOVERY_ENABLED',
                     'NEXUS_BOOKING_PROFESSIONAL_NOTICE_ENABLED','NEXUS_OPERATOR_WHATSAPP_ENABLED'):
            for value in ('','true','0'):
                with patch.dict(self.env,{flag:value}):
                    with self.assertRaises(PermissionError):self.recover()
        with self.assertRaises(PermissionError):self.recover(signature='sha256='+'0'*64)

    def test_signed_different_sender_event_or_button_never_recovers(self):
        for field,value in [('from','5511900000008'),('id','wamid.other')]:
            body=json.loads(self.raw);body['entry'][0]['changes'][0]['value']['messages'][0][field]=value
            raw=json.dumps(body).encode();sig='sha256='+hmac.new(signed.SECRET,raw,hashlib.sha256).hexdigest()
            with self.assertRaises(PermissionError):self.recover(raw=raw,signature=sig)
        raw=signed.Tests.make_raw(self,'wamid.recover.notice','NXS1.'+'f'*64)
        sig='sha256='+hmac.new(signed.SECRET,raw,hashlib.sha256).hexdigest()
        with self.assertRaises(PermissionError):self.recover(raw=raw,signature=sig)

    def test_no_existing_attempt_is_eligible_even_rejected_or_unknown(self):
        for state in ('attempted','unknown','rejected','accepted','delivered','read','failed'):
            self.notice_state=state
            with self.assertRaises(PermissionError):self.recover()
        self.assertEqual(self.http,[])

    def test_patient_receipt_acceptance_exact_reply_and_create_are_required(self):
        for field,values in (('delivery',('none','attempted','unknown','rejected')),
                             ('reply_ref',(False,)),('reply',('wrong',)),('payload',({'unexpected':True},)),
                             ('journal',('staged','unknown')),('consent',(False,))):
            original=getattr(self.f,field)
            for value in values:
                setattr(self.f,field,value)
                with self.assertRaises(PermissionError):self.recover()
            setattr(self.f,field,original)

    def test_current_booking_origin_and_pending_change_cannot_be_reused(self):
        for field,value in (('active',False),('revision',1),('pending','change-pending'),('etag','"changed"')):
            original=self.f.book[field];self.f.book[field]=value
            with self.assertRaises(PermissionError):self.recover()
            self.f.book[field]=original
        self.f.origin['occupancy_state']='cancelled'
        with self.assertRaises(PermissionError):self.recover()

    def test_expired_offer_closed_window_and_old_run_fail_closed(self):
        now=self.f.now;self.f.now+=timedelta(seconds=60)
        with self.assertRaises(PermissionError):self.recover()
        self.f.now=now;self.f.recorded=self.f.window[0]-timedelta(seconds=1)
        with self.assertRaises(PermissionError):self.recover()
        self.f.recorded=now;self.f.window=(now-timedelta(hours=2),now,7200,'run-one')
        self.f.history['run-one']=self.f.window[:3]
        with self.assertRaises(PermissionError):self.recover()

    def test_mutated_authority_flags_contact_recipient_or_run_after_capture_never_send(self):
        def new_run():
            self.f.window=self.f.window[:3]+('run-two',)
            self.f.history['run-two']=self.f.window[:3]
        changes=[lambda:setattr(self.f,'allowed',False),lambda:setattr(self.f,'consent',False),
                 lambda:self.env.update(NEXUS_BOOKING_PROFESSIONAL_NOTICE_RECOVERY_ENABLED='0'),
                 lambda:self.env.update(NEXUS_OPERATOR_WHATSAPP_ALLOWED_TO='5511900000007'),
                 new_run]
        # A fresh fixture for each independently revoked authority.
        for mutation in changes:
            snapshot=(self.f.allowed,self.f.consent,dict(self.env),self.f.window)
            self.recover();mutation()
            with self.assertRaises(PermissionError):self.dispatch()
            self.assertEqual(self.http,[]);self.assertIsNone(self.h._entry)
            self.f.allowed,self.f.consent,env,self.f.window=snapshot;self.env.clear();self.env.update(env)

    def test_policy_read_crossing_deadline_is_rejected_with_fresh_db_clock(self):
        original=self.f.engine.factory.check_ready
        def slow(**kwargs):
            result=original(**kwargs);self.f.now+=timedelta(seconds=60);return result
        with patch.object(self.f.engine.factory,'check_ready',side_effect=slow):
            with self.assertRaises(PermissionError):self.recover()

    def test_expiry_after_claim_never_reaches_http_and_attempt_stays_closed(self):
        self.recover()
        def race(env,**kwargs):
            self.assertTrue(kwargs['current_authority']());self.notice_state='attempted'
            self.f.now+=timedelta(seconds=60)
            if kwargs['current_authority']() is not True:raise PermissionError()
            self.fail('Expired proof reached HTTP')
        task,_=self.h.queue_task(send_env=self.env)
        with patch.object(notice,'notify_applied_booking',side_effect=race):
            with self.assertRaises(PermissionError):task()
        self.assertEqual(self.notice_state,'attempted');self.assertEqual(self.http,[])
        self.assertIsNone(self.h._entry)

    def test_policy_and_credential_expiry_during_last_read_fail_closed(self):
        for target,field in ((self.f.policy,'valid_until'),(self.credential,'expires_at')):
            now=self.f.now;original=getattr(target,field)
            setattr(target,field,now+timedelta(seconds=5))
            def slow(**kwargs):
                self.f.now+=timedelta(seconds=6)
                return self.f.policy,self.credential
            with patch.object(self.f.engine.factory,'check_ready',side_effect=slow):
                with self.assertRaises(PermissionError):self.recover()
            self.f.now=now;setattr(target,field,original)

    def test_original_sender_claim_wins_after_capture_without_second_send(self):
        self.recover();self.notice_state='attempted'
        task,_=self.h.queue_task(send_env=self.env)
        with patch.object(notice,'notify_applied_booking') as bridge:
            with self.assertRaises(PermissionError):task()
        bridge.assert_not_called();self.assertEqual(self.http,[])

    def test_sender_unique_claim_closes_race_after_last_unattempted_read(self):
        self.recover()
        def bridge(env,**kwargs):
            config=operator._config(env)
            doc=dict(request_id=notice.booking_notice_request_id(kwargs['clinic_id'],kwargs['operation_id']),
                     to=config['recipient'],text=notice.NOTICE_TEXT)
            return operator.send_once(config,doc,pre_http_check=kwargs['current_authority'])
        def original_wins(*args):
            self.notice_state='attempted'
            return False
        task,_=self.h.queue_task(send_env=self.env)
        with patch.object(notice,'notify_applied_booking',side_effect=bridge), \
                patch.object(operator,'_claim',side_effect=original_wins),patch.object(operator,'_post_once') as http:
            result=task()
        self.assertEqual(result['state'],'attempted');self.assertEqual(result['external_attempts_this_call'],0)
        http.assert_not_called();self.assertIsNone(self.h._entry)

    def test_missing_protected_change_composition_is_ineligible(self):
        self.worker._composition._cancel=None
        with self.assertRaises(PermissionError):self.recover()


if __name__=='__main__':unittest.main()
