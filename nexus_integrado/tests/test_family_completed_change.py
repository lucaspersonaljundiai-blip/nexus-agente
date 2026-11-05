"""First-change ACK proof with real validation and scripted transactional rows.

No PostgreSQL/provider execution: the local PG supervisor runner covers that
boundary separately. HMAC and WSGI tests use the existing SQLite host fixture.
"""
import hashlib
import hmac
import io
import json
import os
import unittest
from copy import deepcopy
from datetime import timedelta
from unittest.mock import patch

import test_family_cancel_integration_pg as cancel_fixture
import test_family_reschedule_integration_v3 as move_fixture
import test_family_ephemeral_recipient as handoff_fixture
from nexus_adaptacao.family_cancel_integration_pg import FamilyCancelIntegrationPG
from nexus_adaptacao.family_reserved_queue import ReservedQueue, QueueUnavailable
from nexus_adaptacao.meta_webhook_application import application


class CompletedChangeTests(unittest.TestCase):
    def setUp(self):
        original=cancel_fixture.Cursor.execute
        def execute(cur,sql,args=()):
            owner=cur.owner
            if sql.startswith('SELECT opens_at,closes_at,duration_seconds,active_run_id'):
                cur.calls.append((sql,args));owner.sql.append(sql);cur.result=owner.window
            elif sql.startswith('SELECT opens_at,closes_at,duration_seconds FROM nexus_family_pilot_window_history'):
                cur.calls.append((sql,args));owner.sql.append(sql);cur.result=owner.window_history.get(args[1])
            elif sql.startswith('SELECT recorded_at FROM nexus_family_pilot_events') and hasattr(owner,'window'):
                cur.calls.append((sql,args));owner.sql.append(sql);cur.result=(owner.now,)
            elif sql.startswith('SELECT operation_id,challenge,snapshot_json,expires_at'):
                cur.calls.append((sql,args));owner.sql.append(sql);cur.result=None
                c=owner.confirm
                if c and args==('clinic',owner.contact,c[3]):cur.result=(c[5],c[0],c[1],c[2])
            elif sql.startswith('SELECT o.state,o.fingerprint') and 'e.reply_text' in sql:
                cur.calls.append((sql,args));owner.sql.append(sql);cur.result=None
                if getattr(owner,'reply_ref',False):
                    o,b,c=owner.op,owner.book,owner.origin
                    cur.result=(o['state'],o['fingerprint'],o['confirmation_reference'],o['confirmation_digest'],
                        b['active'],b['pending'],b['revision'],c['occupancy_state'],owner.source[2],owner.source[0],owner.source[1])
            else:original(cur,sql,args)
        p=patch.object(cancel_fixture.Cursor,'execute',execute);p.start();self.addCleanup(p.stop)

    def fixture(self,moving=False,window=False):
        f=move_fixture.RescheduleTests('runTest') if moving else cancel_fixture.Tests('runTest')
        f.setUp();self.addCleanup(f.doCleanups)
        if window:
            self.assertFalse(moving)
            opens=f.now-timedelta(minutes=1)
            f.window=(opens,opens+timedelta(seconds=7200),7200,'run-one')
            f.window_history={'run-one':f.window[:3]}
            f.engine.run_window_required=True
        if moving:f.confirm();owner=f.f
        else:f.confirm_cancel();owner=f
        self.assertEqual(owner.run_cancel().state,'applied')
        owner.source=(owner.source[0],None,'accepted');owner.reply_ref=True
        c=owner.confirm
        args=dict(clinic='clinic',contact=owner.contact,event=c[3],
            button=owner.engine._button(b'k'*32,'clinic',owner.contact,c[0],c[1],'confirm'),
            digest_key=b'k'*32,send_env={'NEXUS_FAMILY_SEND_ALLOWED_ROLE':'PAI'})
        return owner,args

    def test_both_applied_changes_ack_with_only_reads_and_no_provider_calls(self):
        for moving in (False,True):
            with self.subTest(moving=moving):
                f,args=self.fixture(moving)
                before=deepcopy((f.origin,f.book,f.op,f.applied,f.source,f.confirm));http=list(f.http);start=len(f.sql)
                self.assertTrue(f.engine.completed_confirmation(**args))
                self.assertTrue(f.engine.completed_confirmation(**args))
                self.assertEqual((f.origin,f.book,f.op,f.applied,f.source,f.confirm),before)
                self.assertEqual(f.http,http)
                self.assertTrue(all(s.lstrip().startswith(('SELECT','SHOW')) for s in f.sql[start:]))
                self.assertFalse(any('FOR UPDATE' in s for s in f.sql[start:]))

    def test_unknown_and_patient_output_not_accepted_never_ack(self):
        for moving in (False,True):
            for state in ('none','queued','attempted','unknown','rejected'):
                with self.subTest(moving=moving,state=state):
                    f,args=self.fixture(moving);f.source=(f.source[0],None,state)
                    self.assertFalse(f.engine.completed_confirmation(**args))
            f,args=self.fixture(moving);f.op['state']='unknown'
            self.assertFalse(f.engine.completed_confirmation(**args))

    def test_missing_receipt_or_wrong_reply_never_ack(self):
        for moving in (False,True):
            f,args=self.fixture(moving);f.reply_ref=False
            self.assertFalse(f.engine.completed_confirmation(**args))
            f.reply_ref=True;original=f.source
            for reply,payload in (('Agendamento criado.',None),(original[0],{'unexpected':True})):
                f.source=(reply,payload,'accepted')
                self.assertFalse(f.engine.completed_confirmation(**args))

    def test_foreign_identity_bad_button_and_wrong_key_never_ack(self):
        f,args=self.fixture()
        for changes in ({'clinic':'foreign'},{'contact':'f'*64},{'event':'f'*64},
                        {'button':'NXS1.'+'f'*64},{'digest_key':b'z'*32}):
            with self.subTest(changes=changes):
                self.assertFalse(f.engine.completed_confirmation(**(args|changes)))

    def test_confirmation_ttl_policy_and_consent_are_preserved(self):
        for moving in (False,True):
            f,args=self.fixture(moving);f.now=f.confirm[2]
            self.assertFalse(f.engine.completed_confirmation(**args))
            f,args=self.fixture(moving);f.allowed=False
            self.assertFalse(f.engine.completed_confirmation(**args))
            f,args=self.fixture(moving);f.consent=False
            self.assertFalse(f.engine.completed_confirmation(**args))

    def test_expiry_during_final_policy_revalidation_never_ack(self):
        f,args=self.fixture()
        original=f.engine._policy;count=[0]
        def delayed(**kwargs):
            result=original(**kwargs);count[0]+=1
            if count[0]==2:f.now=f.confirm[2]
            return result
        with patch.object(f.engine,'_policy',side_effect=delayed):
            self.assertFalse(f.engine.completed_confirmation(**args))
        self.assertEqual(count[0],2)

    def test_current_run_history_and_window_remain_required(self):
        f,args=self.fixture(window=True)
        self.assertEqual(json.loads(f.confirm[1])['run']['run_id'],'run-one')
        start=len(f.sql)
        self.assertTrue(f.engine.completed_confirmation(**args))
        self.assertTrue(any('FOR SHARE' in sql for sql in f.sql[start:]))
        self.assertTrue(all(sql.lstrip().startswith(('SELECT','SHOW')) for sql in f.sql[start:]))
        original=f.window
        f.window=(*original[:3],'run-two');f.window_history['run-two']=original[:3]
        self.assertFalse(f.engine.completed_confirmation(**args))
        f.window=original;f.window_history['run-one']=(original[0],original[1],3600)
        self.assertFalse(f.engine.completed_confirmation(**args))
        f.window_history['run-one']=original[:3];f.now=original[1]
        self.assertFalse(f.engine.completed_confirmation(**args))

    def test_wrong_lineage_or_revision_is_not_completed(self):
        for moving in (False,True):
            for field,value in (('pending','foreign'),('revision',2),('revision',True),('event','foreign')):
                f,args=self.fixture(moving);f.book[field]=value
                self.assertFalse(f.engine.completed_confirmation(**args))
            f,args=self.fixture(moving);f.op['confirmation_digest']='f'*64
            self.assertFalse(f.engine.completed_confirmation(**args))
            f,args=self.fixture(moving);f.applied['event']='foreign'
            self.assertFalse(f.engine.completed_confirmation(**args))


class SignedChangeAckTests(unittest.TestCase):
    def setUp(self):
        self.f=handoff_fixture.Tests('runTest');self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.h=self.f.handoff
        self.change=object.__new__(FamilyCancelIntegrationPG)
        self.change.provider=self.h._worker._provider
        self.h._worker._composition._cancel=self.change
        self.args=dict(raw=self.f.raw,clinic_id='nexus-piloto',digest_key=handoff_fixture.KEY,
            phone_id=handoff_fixture.PHONE,signature=self.f.signature,app_secret=handoff_fixture.SECRET,
            routes={'nexus-piloto':handoff_fixture.PHONE},send_env=self.f.send_env)

    def test_hmac_route_composition_and_live_authority_before_proof(self):
        for changes in ({'signature':'sha256='+'0'*64},{'clinic_id':'foreign'},{'digest_key':b'short'}):
            with patch.object(self.change,'completed_confirmation',return_value=True) as proof:
                self.assertFalse(self.h.completed_change(**(self.args|changes)));proof.assert_not_called()
        self.change.provider=object()
        with patch.object(self.change,'completed_confirmation',return_value=True) as proof:
            self.assertFalse(self.h.completed_change(**self.args));proof.assert_not_called()
        self.change.provider=self.h._worker._provider;self.h._can_execute=lambda:False
        with patch.object(self.change,'completed_confirmation',return_value=True) as proof:
            self.assertFalse(self.h.completed_change(**self.args));proof.assert_not_called()

    def test_signed_identity_is_derived_and_authority_rechecked(self):
        with patch.object(self.change,'completed_confirmation',return_value=True) as proof:
            self.assertTrue(self.h.completed_change(**self.args))
        kwargs=proof.call_args.kwargs
        self.assertEqual(kwargs['contact'],self.f.f.f.contact)
        self.assertEqual(kwargs['event'],self.f.f.f.source)
        def revoked(**kwargs):self.h._can_execute=lambda:False;return True
        with patch.object(self.change,'completed_confirmation',side_effect=revoked):
            self.assertFalse(self.h.completed_change(**self.args))
        self.assertIsNone(self.h._entry)

    def test_wsgi_ack_only_if_change_proof_succeeds_without_queue_or_dispatch(self):
        composition=self.h._worker._composition
        env=dict(self.f.send_env,NEXUS_META_PROBE_ENABLED='1',
            NEXUS_META_APP_SECRET=handoff_fixture.SECRET.decode(),
            NEXUS_META_CLINIC_PHONE_IDS_JSON=json.dumps({'nexus-piloto':handoff_fixture.PHONE}))
        turn={'new':False,'kind':'message','event_digest':self.f.f.f.source}
        for complete,expected in ((True,'200 OK'),(False,'503 Service Unavailable')):
            queue=ReservedQueue(capacity=2,enabled=True);self.addCleanup(queue.shutdown);out={};raw=self.f.raw
            request={'PATH_INFO':'/webhooks/whatsapp','REQUEST_METHOD':'POST','QUERY_STRING':'',
                'CONTENT_TYPE':'application/json','CONTENT_LENGTH':str(len(raw)),'wsgi.input':io.BytesIO(raw),
                'HTTP_X_HUB_SIGNATURE_256':self.f.signature}
            with patch.dict(os.environ,env,clear=True),patch.object(composition,'ingest',return_value=turn),\
                 patch.object(self.h,'recover_redelivery',side_effect=PermissionError()),\
                 patch.object(self.h,'completed_confirmation',return_value=False),\
                 patch.object(self.change,'completed_confirmation',return_value=complete),\
                 patch.object(self.h._worker,'recover_selection',side_effect=PermissionError()),\
                 patch.object(self.h._worker,'run_once') as worker,\
                 patch.object(self.change,'run_once') as change,\
                 patch.object(self.h,'queue_task') as task:
                b''.join(application(request,lambda status,headers:out.update(status=status),
                    calendar_pilot=composition,recipient_handoff=self.h,pilot_queue=queue))
            self.assertEqual(out['status'],expected)
            worker.assert_not_called();change.assert_not_called();task.assert_not_called()
            with self.assertRaises(QueueUnavailable):queue.take()


if __name__=='__main__':unittest.main()
