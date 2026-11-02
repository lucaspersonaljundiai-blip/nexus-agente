"""Composed cancellation with scripted DBAPI and real stages/candidate/projection.
No PostgreSQL, credentials, network or messages. The SQL emulator is not a PG test.
"""
import unittest,json,hashlib
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace as NS
from unittest.mock import patch
import test_first_cancel_claim_v3 as fixture
from nexus_adaptacao import family_cancel_integration_pg as m
from nexus_adaptacao import google_create_origin_release as hook
from nexus_adaptacao import google_shared_occupancy_projection as projection
from nexus_adaptacao.family_calendar_write_pg import BookingBinding,_encode
from nexus_adaptacao.calendar_write_candidate import WriteIntent,CalendarWriteCandidate,TestCalendarGrant,HttpResponse,WRITE_SCOPE

class Cursor(fixture.Cursor):
    def __init__(self,owner):
        self.owner=owner
        super().__init__(owner.origin,owner.op,owner.applied,owner.book)
        self.rowcount=1;self.rows=[]
    def close(self):pass
    def fetchone(self):
        row=self.result;self.result=None;return row
    def fetchmany(self,n):return self.rows[:n]
    def execute(self,sql,args=()):
        o=self.owner;self.result=None;self.rowcount=1
        self.calls.append((sql,args));o.sql.append(sql)
        if sql=='SELECT CLOCK_TIMESTAMP()':self.result=(o.now,)
        elif sql.startswith('SELECT j.binding_json'):
            if args!=('clinic',o.contact):return
            self.result=(_encode(o.binding),'applied',o.binding.intent.event_id,o.etag,o.binding.source_event_digest,o.offer,o.consent,o.role)
        elif sql.startswith('SELECT confirmation_event FROM'):
            self.result=(o.confirm[3],) if o.confirm else None
        elif sql.startswith('INSERT INTO nexus_family_cancel_confirmations'):
            clinic,contact,revision,challenge,snapshot,event,expires=args
            assert revision==0
            o.confirm=[challenge,snapshot,expires,None,None,None]
        elif sql.startswith('SELECT challenge,snapshot_json'):
            if args==('clinic',o.contact) and o.confirm:self.result=tuple(o.confirm[:4])
        elif sql.startswith('UPDATE nexus_family_cancel_confirmations'):
            event,digest,operation,clinic,contact,revision,challenge=args
            assert revision==0
            if o.confirm[0]!=challenge or o.confirm[3] is not None:self.rowcount=0
            else:o.confirm[3:]=[event,digest,operation]
        elif sql.startswith('SELECT snapshot_json,confirmation_event'):
            if o.confirm and args==('clinic',o.contact,o.confirm[5]):
                c=o.confirm;self.result=(c[1],c[3],c[4],c[2],c[0])
        elif sql.startswith('SELECT sender_digest,reply_text'):
            self.result=(o.contact,*o.source)
        elif sql.startswith('SELECT state,fingerprint'):
            self.result=tuple(o.op[k] for k in ('state','fingerprint','confirmation_reference','confirmation_digest'))
        elif sql.startswith('SELECT o.state,o.operation'):
            op,b,e,c=o.op,o.book,o.applied,o.origin
            self.result=(op['state'],op['operation'],op['occupancy_version'],op['fingerprint'],op['confirmation_reference'],op['confirmation_digest'],op['source_occupancy_digest'],op['occupancy_fingerprint'],b['active'],b['pending'],b['revision'],b['event'],e['revision'],e['event'],e['resulting_etag'],e['source_booking_revision'],e['source_occupancy_digest'],e['result_occupancy_digest'],e['occupancy_fingerprint'],c['occupancy_version'],c['occupancy_state'],c['occupancy_release_json'])
        elif sql.startswith('SELECT e.reply_text'):
            self.result=(*o.source,o.consent,o.role)
        elif sql.startswith('UPDATE nexus_family_pilot_events'):
            if o.source!=('',None,'none'):self.rowcount=0
            else:o.source=(args[0],None,'queued')
        elif sql.startswith('SELECT o.state,o.fingerprint'):
            op,b,c=o.op,o.book,o.origin
            if op:self.result=(op['state'],op['fingerprint'],op['confirmation_reference'],op['confirmation_digest'],b['active'],b['pending'],b['revision'],c['occupancy_state'],o.source[2])
        elif sql.startswith('INSERT INTO morpheus_changes_v1.bookings'):
            columns=sql.split('(',1)[1].split(')',1)[0].split(',')
            o.book.clear();o.book.update(dict(zip(columns,args)));self.result=(o.book['booking'],)
        elif sql.startswith('SELECT '+','.join(projection._CREATE)+' FROM'):
            self.rows=[tuple((o.origin|{'booking_id':'booking'})[k] for k in projection._CREATE)]
        elif sql.startswith('SELECT '+','.join(projection._BOOK)+' FROM'):
            self.rows=[tuple((o.book|{'booking':'booking'})[k] for k in projection._BOOK)] if o.book else []
        elif sql.startswith('SELECT '+','.join(projection._OP)+' FROM'):
            self.rows=[tuple(o.op[k] for k in projection._OP)] if o.op else []
        elif sql.startswith('SELECT e.operation_id'):
            self.rows=[tuple((o.applied|{'operation_id':o.op['operation_id']})[k] for k in projection._EVENT)] if o.applied else []
        else:
            super().execute(sql,args)
            o.op=self.op;o.book=self.booking;o.applied=self.event

class Tests(unittest.TestCase):
    def setUp(self):
        f=fixture.ClaimTests();f.setUp();self.addCleanup(f.doCleanups)
        self.contact='e'*64;self.role='PAI';self.consent=True;self.confirm=None
        self.origin=f.c.origin;self.book=f.c.booking;self.op={};self.applied={};self.sql=[]
        self.now=f.ref.starts_at-timedelta(minutes=5);self.etag='"etag"';self.source=('',None,'none')
        data=json.loads(self.origin['confirmation_json']);data.update(patient_ref=self.contact,confirmation_ref='a'*64)
        self.origin.update(confirmation_json=m._json(data),confirmation_ref='a'*64)
        self.offer=m._json({'clinic':'clinic','contact':self.contact})
        intent=WriteIntent('clinic','calendar','professional','unit','booking','create-operation','create',f.ref.starts_at,f.ref.ends_at)
        self.binding=BookingBinding(intent,'slot',self.contact,'a'*64,m._sha(self.offer),'revision','evidence')
        self.origin['event_id']=intent.event_id
        self.book.update(event=intent.event_id,pending=None)
        self.ref=replace(f.ref,event_id=intent.event_id,confirmation_ref='a'*64,confirmation_sha256=m._sha(self.origin['confirmation_json']))
        self.book['origin_claim_reference']=hook._canonical(self.ref)
        self.commits=0;self.fail_commit=None;self.http=[];self.timeout=False;self.allowed=True
        self.policy=NS(valid_until=self.now+timedelta(hours=1))
        self.scope=NS(begin=lambda cur:cur.execute(hook.SHARED_OCCUPANCY_LOCK_SQL,('lock',)))
        owner=self
        class Provider:
            connect=lambda _:owner.connect()
            _config=lambda _,cur,clinic:None
            @contextmanager
            def __call__(self,clinic,contact):
                if clinic!='clinic' or contact!=owner.contact:raise PermissionError()
                yield owner.scope
        class Factory:
            _authority=NS(_context=NS(expires_at=self.now+timedelta(hours=1)))
            def check_ready(self,**kwargs):
                if not owner.allowed:raise PermissionError()
                return owner.policy,None
            def __call__(self,cmd,guard):
                owner.assertTrue(owner.op);owner.assertGreater(owner.commits,1)
                grant=TestCalendarGrant('clinic','calendar','professional','unit',owner.now+timedelta(hours=1),'x'*30,(WRITE_SCOPE,),True)
                def transport(req):
                    owner.http.append(req.method)
                    if req.method=='DELETE':
                        owner.assertEqual(req.headers['If-Match'],owner.etag)
                        if owner.timeout:raise TimeoutError()
                        return HttpResponse(204)
                    i=cmd.intent
                    return HttpResponse(200,dict(id=i.event_id,etag=owner.etag,status='confirmed',summary='NEXUS - TESTE FICTICIO',
                        start={'dateTime':i.start.isoformat()},end={'dateTime':i.end.isoformat()},extendedProperties={'private':{'nexusOwner':i.owner}}))
                return CalendarWriteCandidate(grant,transport=transport,clock=lambda:owner.now,prewrite_check=guard)
        self.engine=object.__new__(m.FamilyCancelIntegrationPG);self.engine.provider=Provider();self.engine.factory=Factory()
    @contextmanager
    def connect(self):
        before=deepcopy((self.origin,self.book,self.op,self.applied,self.source,self.confirm))
        try:yield NS(cursor=lambda:Cursor(self))
        except Exception:
            self.origin,self.book,self.op,self.applied,self.source,self.confirm=before
            raise
        self.commits+=1
        if self.commits==self.fail_commit:raise OSError('lost commit ACK')
    def turn(self,text,kind='text',event='b'*64,contact=None):
        plan={};pending={}
        with self.connect() as conn:
            answer=self.engine.turn(conn.cursor(),scope=self.scope,clinic='clinic',contact=contact or self.contact,
                text=text,input_kind=kind,event_digest=event,digest_key=b'k'*32,reply_plan=plan,pending=pending)
        return answer,plan,pending
    def confirm_cancel(self):
        _,plan,_=self.turn('CANCELAR')
        button=plan['interactive']['action']['buttons'][0]['reply']['id']
        _,_,pending=self.turn(button,'button_reply','c'*64)
        return pending
    def run_cancel(self):return self.engine.run_once(clinic='clinic',contact=self.contact,operation=self.confirm[5])
    def test_composed_confirmation_claim_delete_release_outbox_and_recovery(self):
        self.confirm_cancel();result=self.run_cancel()
        self.assertEqual(result,m.CancelProgress('applied',True,True))
        self.assertEqual(self.http,['GET','DELETE']);self.assertEqual(self.origin['occupancy_state'],'cancelled')
        self.assertEqual(self.engine.recover(clinic='clinic',contact=self.contact,operation=self.confirm[5]),result)
        self.assertEqual(self.http,['GET','DELETE'])
    def test_identity_confirmation_snapshot_and_consent(self):
        _,plan,_=self.turn('CANCELAR');button=plan['interactive']['action']['buttons'][0]['reply']['id']
        self.assertIsNone(self.turn(button,'button_reply',contact='f'*64)[0])
        self.assertIsNone(self.confirm[3])
        self.assertIsNone(self.turn(button,'text')[0]);self.assertIsNone(self.confirm[3])
        self.book['etag']='"changed"'
        with self.assertRaises(ValueError):self.turn(button,'button_reply')
        self.book['etag']=self.etag;self.consent=False
        with self.assertRaises(PermissionError):self.turn(button,'button_reply')
        self.assertEqual(self.http,[])
    def test_duplicate_confirmation_and_unknown_are_not_new_delete(self):
        self.confirm_cancel();before=deepcopy(self.confirm)
        self.turn('NXS1.'+'f'*64,'button_reply','d'*64)
        self.assertEqual(self.confirm,before)
        self.timeout=True;self.assertEqual(self.run_cancel().state,'reconciliation_required')
        self.assertEqual(self.run_cancel().state,'reconciliation_required')
        self.assertEqual(self.http.count('DELETE'),1);self.assertEqual(self.source,('',None,'none'))
        self.assertTrue(self.book['active'])
    def test_claim_and_final_commit_lost_ack(self):
        self.confirm_cancel();self.fail_commit=self.commits+2
        self.assertEqual(self.run_cancel().state,'reconciliation_required');self.assertEqual(self.http,[])
        self.assertEqual(self.run_cancel().state,'reconciliation_required');self.assertEqual(self.http,[])
    def test_final_commit_lost_ack_recovers_without_second_delete(self):
        self.confirm_cancel();self.fail_commit=self.commits+4
        self.assertEqual(self.run_cancel().state,'reconciliation_required')
        result=self.engine.recover(clinic='clinic',contact=self.contact,operation=self.confirm[5])
        self.assertEqual(result,m.CancelProgress('applied',True,True));self.assertEqual(self.http.count('DELETE'),1)
    def test_create_initial_booking_is_v3_and_links_actual_origin(self):
        self.book={}
        with self.connect() as conn:m.stage_initial_booking(conn.cursor(),self.binding,NS(state='applied',etag=self.etag))
        self.assertEqual(self.book['occupancy_version'],3)
        self.assertEqual(self.book['origin_claim_reference'],hook._canonical(self.ref))
        self.confirm_cancel();self.assertEqual(self.run_cancel().state,'applied')

class PolicyTests(unittest.TestCase):
    def setUp(self):
        import test_family_operator_write_factory as writefixture
        self.f=writefixture.Tests();self.f.setUp();self.addCleanup(self.f.doCleanups)
    def test_cancel_does_not_reuse_create_permission(self):
        factory=self.f.factory
        with self.assertRaises(PermissionError):factory.check_ready(operation='cancel')
        factory._cancel_enabled=True
        # Missing migration: old row has no cancellation column; fail closed.
        with self.assertRaises(PermissionError):factory.check_ready(operation='cancel')
        self.f.policy.append(False)
        with self.assertRaises(PermissionError):factory.check_ready(operation='cancel')
        self.f.policy[-1]=True;self.f.policy[4]=False
        p,_=factory.check_ready(operation='cancel')
        self.assertTrue(p.cancel_authorized);self.assertFalse(p.create_authorized)
        self.f.policy[-1]=False
        with self.assertRaises(PermissionError):factory.check_ready(operation='cancel')

class HostTests(unittest.TestCase):
    def test_unrelated_human_command_does_not_require_cancel_policy(self):
        adapter=object.__new__(m.FamilyCancelIntegrationPG)
        self.assertIsNone(adapter.turn(None,scope=None,clinic='clinic',contact='contact',
            text='HUMANO',input_kind='text',event_digest=None,digest_key=None,
            reply_plan={},pending={}))

    def test_signed_cancel_uses_existing_queue_and_handoff_after_response(self):
        import test_family_supervised_host as hostfixture
        from threading import Event
        f=hostfixture.Tests();f.setUp();self.addCleanup(f.doCleanups)
        composition=f.host._worker._composition
        self.assertIsNone(composition._cancel)
        engine=m.FamilyCancelIntegrationPG(provider=f.f.provider,
            factory=composition._adapter._candidate,enabled=True)
        composition._cancel=engine
        clinic=f.host._worker._authority._binding[1]
        parsed=hostfixture.pilot._parse(f.raw,phone_id=hostfixture.PHONE)
        event=hostfixture.pilot._digest(hostfixture.KEY,'family_pilot_event',clinic,
            parsed['kind'],parsed['provider_id'],parsed.get('status',''))
        contact=hostfixture.pilot._digest(hostfixture.KEY,'family_contact',clinic,parsed['sender'])
        turn=dict(new=True,reply=None,event_digest=event,kind='message',
            _private_cancel=(clinic,contact,event,'cancel-operation',
                             (f.f.f.now+timedelta(minutes=1)).isoformat(),'PAI'))
        completed=Event();calls=[]
        def run(**kwargs):
            self.assertTrue(composition._adapter._candidate._can_execute())
            calls.append(kwargs);return m.CancelProgress('applied',True,True)
        def prepared(*args,**kwargs):
            self.assertTrue(kwargs['pre_http_check']())
            completed.set();return {'sent':False}  # No transport is invoked.
        with patch.object(composition,'ingest',return_value=turn),patch.object(engine,'current'),\
             patch.object(engine,'run_once',side_effect=run),\
             patch('nexus_adaptacao.family_pilot_send_once.send_prepared_reply_once',side_effect=prepared):
            f.host.start()
            out,response=f.receive()
            self.assertEqual(out['status'],'200 OK');self.assertEqual(calls,[])
            self.assertEqual(b''.join(response),b'ok');self.assertTrue(completed.wait(2))
            self.assertEqual(len(calls),1);self.assertEqual(calls[0]['contact'],contact)
            self.assertEqual(f.send_count,[])
            self.assertTrue(f.host.stop(timeout=2))
    def test_patient_turn_requires_open_window_and_booked_stage(self):
        from nexus_adaptacao import family_pilot_pg as p
        from unittest.mock import Mock
        adapter=Mock();adapter.turn.return_value='confirm cancellation'
        kwargs=dict(enforce_window=True,capture_confirmation=True,_confirmation_event_digest='b'*64,
            _calendar=object(),_calendar_pending={},offer_ttl_seconds=60,digest_key=b'x'*32,
            reply_plan={},_cancel=adapter,_cancel_pending={})
        with patch.object(p,'_get_session',return_value={'stage':'booked'}),\
             patch('nexus_adaptacao.family_pilot_window.phase',return_value='closed'):
            p._patient_turn(Mock(),'clinic','a'*64,'CANCELAR',**kwargs)
            adapter.turn.assert_not_called()
        with patch.object(p,'_get_session',return_value={'stage':'booked'}),\
             patch('nexus_adaptacao.family_pilot_window.phase',return_value='open'):
            self.assertEqual(p._patient_turn(Mock(),'clinic','a'*64,'CANCELAR',**kwargs),'confirm cancellation')
            self.assertEqual(adapter.turn.call_args.kwargs['event_digest'],'b'*64)
