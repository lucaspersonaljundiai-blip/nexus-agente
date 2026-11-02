"""Offline, same-process ephemeral handoff. No real patient or providers.

Journal, authority, worker and sender run actual code on translated SQLite and
synthetic encrypted records; Meta/Google transports and scheduler are fakes.
"""
from contextlib import closing
from datetime import timedelta
from unittest.mock import patch
import copy,hashlib,hmac,json,sqlite3,unittest
import io,os,re
import test_family_supervised_renewal as renewal
from test_family_pilot_pg import event,PHONE,PATIENT
from test_family_pilot_offer_snapshot import KEY
from nexus_adaptacao import family_pilot_pg as pilot
from nexus_adaptacao.family_ephemeral_recipient import EphemeralRecipientHandoff

CLINIC='nexus-piloto'
SECRET=b'fixture-meta-secret-0123456789abcdef'
class Timer:
    def __init__(self,callback):self.callback=callback;self.cancelled=False
    def cancel(self):self.cancelled=True
    def fire(self):
        if not self.cancelled:self.callback()
class Response:
    status=200
    def __enter__(self):return self
    def __exit__(self,*args):pass
    def read(self,n):return b'{"messages":[{"id":"wamid.synthetic.fixture"}]}'

class Tests(unittest.TestCase):
    def setUp(self):
        # Build the entire synthetic authority/HMAC/binding chain for the exact
        # tenant accepted by the real receipt guard, not a patched authorization.
        for module in (renewal, renewal.authfixture, renewal.authfixture.fixture):
            clinic_patch=patch.object(module,'FIXTURE_CLINIC',CLINIC)
            clinic_patch.start();self.addCleanup(clinic_patch.stop)
        # Synthetic PostgreSQL privilege catalogue, never actual ACL evidence.
        self.reply_acl=set()
        for table,columns,privilege in (
            ('nexus_family_reply_refs','clinic_id provider_ref event_digest','INSERT'),
            ('nexus_family_reply_refs','clinic_id provider_ref event_digest','SELECT'),
            ('nexus_family_reply_receipts','clinic_id provider_ref provider_state','INSERT'),
            ('nexus_family_reply_receipts','clinic_id provider_ref provider_state','SELECT'),
            ('nexus_family_pilot_events','clinic_id event_digest sender_digest reply_text reply_payload delivery_state','SELECT'),
            ('nexus_family_pilot_events','delivery_state','UPDATE'),
            ('nexus_family_pilot_contacts','clinic_id contact_digest consent_confirmed role','SELECT')):
            self.reply_acl.update(('public.'+table,column,privilege) for column in columns.split())
        original_execute=renewal.Cursor.execute
        def catalogue(cur,sql,args=()):
            if sql.lstrip().startswith("SELECT current_user='nexus_pilot_runtime_v1'"):
                requested=re.findall(r"\('([^']+)','([^']+)','([^']+)'\)",sql)
                self.assertEqual(len(requested),23)
                cur.special=(all(item in self.reply_acl for item in requested),)
                return
            return original_execute(cur,sql,args)
        catalogue_patch=patch.object(renewal.Cursor,'execute',catalogue)
        catalogue_patch.start();self.addCleanup(catalogue_patch.stop)
        identity='wamid.ephemeral.synthetic'
        self.raw=self.make_raw(identity,'NXS1.'+'a'*64)
        parsed=pilot._parse(self.raw,phone_id=PHONE)
        self.f=renewal.Tests('runTest')
        self.f.fixture_contact=pilot._digest(KEY,'family_contact',CLINIC,PATIENT)
        self.f.fixture_source=pilot._digest(KEY,'family_pilot_event',CLINIC,parsed['kind'],parsed['provider_id'],parsed.get('status',''))
        self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.f.f.now+=timedelta(seconds=1);self.f.renew();self.binding=self.f.stage()
        code=pilot._offer_code(self.f.offer,'slot','confirm',KEY)
        self.raw=self.make_raw(identity,code)
        self.signature='sha256='+hmac.new(SECRET,self.raw,hashlib.sha256).hexdigest()
        self.turn={'new':True,'reply':None,'event_digest':self.f.f.source,
            '_private_staged':(CLINIC,self.f.f.contact,self.f.f.source,
                               self.binding.intent.operation_id,self.f.offer['expires'],'PAI')}
        self.timers=[]
        def schedule(deadline,callback):
            timer=Timer(callback);self.timers.append((deadline,timer));return timer
        self.schedule=schedule
        self.handoff=EphemeralRecipientHandoff(worker=self.f.worker,schedule_expiry=schedule,clock=lambda:self.f.f.now,enabled=True)
        self.send_env={'NEXUS_META_FAMILY_PILOT_ENABLED':'1','NEXUS_META_FAMILY_PILOT_SEND_ENABLED':'1',
            'NEXUS_META_FAMILY_SEND_APPROVED':'1','NEXUS_FAMILY_SEND_ALLOWED_ROLE':'PAI',
            'NEXUS_META_TEST_PHONE_NUMBER_ID':PHONE,'NEXUS_META_EVENT_DIGEST_KEY':KEY.decode(),
            'NEXUS_META_ACCESS_TOKEN':'fixture-token-not-real-'+'x'*32,
            'NEXUS_META_GRAPH_VERSION':'v24.0','NEXUS_META_POSTGRES_DSN':'postgresql://fixture'}
        with closing(sqlite3.connect(self.f.f.path)) as db,db:
            db.executescript('''CREATE TABLE nexus_family_reply_refs(clinic_id TEXT,provider_ref TEXT,event_digest TEXT,PRIMARY KEY(clinic_id,provider_ref),UNIQUE(clinic_id,event_digest));
                CREATE TABLE nexus_family_reply_receipts(clinic_id TEXT,provider_ref TEXT,provider_state TEXT,PRIMARY KEY(clinic_id,provider_ref,provider_state));''')
    def make_raw(self,identity,choice,sender=PATIENT):
        data=json.loads(event(identity=identity,sender_id=sender))
        msg=data['entry'][0]['changes'][0]['value']['messages'][0]
        msg.pop('text');msg['type']='interactive';msg['interactive']={'type':'button_reply','button_reply':{'id':choice}}
        return json.dumps(data,separators=(',',':')).encode()
    def capture(self,**overrides):
        args=dict(raw=self.raw,turn=self.turn,clinic_id=CLINIC,digest_key=KEY,phone_id=PHONE,
                  signature=self.signature,app_secret=SECRET,routes={CLINIC:PHONE})
        self.handoff.capture(**(args|overrides))
    def dispatch(self,**overrides):
        args=dict(clinic_id=CLINIC,event_id=self.f.f.source,operation_id=self.binding.intent.operation_id,send_env=self.send_env)
        return self.handoff.dispatch_once(**(args|overrides))
    def fake_send(self):
        # Sender's own FOR UPDATE is not the calendar common-lock protocol.
        original=renewal.guard_sql
        def guard(cur,sql):
            if 'JOIN nexus_family_pilot_contacts c' in sql:return
            return original(cur,sql)
        opener=type('Opener',(),{'open':lambda self,request,timeout:Response()})()
        return patch.multiple('nexus_adaptacao.google_service_scram_pg',connect_service=lambda *a,**k:self.f.connect()),patch.object(renewal,'guard_sql',side_effect=guard),patch('urllib.request.build_opener',return_value=opener)
    def test_real_worker_and_sender_after_success_without_duplicate(self):
        before=list(self.f.calls);self.capture();self.assertEqual(self.f.calls,before)
        self.assertNotIn(PATIENT,repr(self.handoff));self.assertEqual(self.f.state()[1],('none',''))
        one,two,three=self.fake_send()
        with one,two,three:
            result=self.handoff.dispatch_pending_once(send_env=self.send_env)
        self.assertTrue(result['meta_accepted']);self.assertEqual(self.f.calls.count('POST'),1)
        self.assertTrue(self.timers[0][1].cancelled)
        with self.assertRaises(PermissionError):self.dispatch()
        self.assertEqual(self.f.calls.count('POST'),1)
    def test_missing_receipt_acl_blocks_real_sender_without_http(self):
        self.capture()
        self.reply_acl.remove(('public.nexus_family_reply_refs','event_digest','INSERT'))
        one,two,_=self.fake_send()
        with one,two,patch('urllib.request.build_opener',side_effect=AssertionError('No HTTP without receipt ACL')):
            with self.assertRaises(PermissionError):self.dispatch()
        self.assertIsNone(self.handoff._entry)
        self.assertEqual(self.f.state()[1][0],'queued')

    def test_unknown_create_never_sends_and_reference_is_consumed(self):
        self.capture();self.f.timeout=True
        with patch('nexus_adaptacao.family_pilot_send_once.send_prepared_reply_once',side_effect=AssertionError('No send')):
            with self.assertRaises(PermissionError):self.dispatch()
        self.assertEqual(self.f.calls.count('POST'),1);self.assertEqual(self.f.state()[1],('none',''))
        with self.assertRaises(PermissionError):self.dispatch()
        self.assertEqual(self.f.calls.count('POST'),1)
    def test_unknown_meta_result_is_never_retried(self):
        self.capture();one,two,_=self.fake_send();calls=[]
        class BrokenOpener:
            def open(self,request,timeout):calls.append(1);raise OSError('synthetic unknown')
        with one,two,patch('urllib.request.build_opener',return_value=BrokenOpener()):
            result=self.dispatch()
        self.assertFalse(result['meta_accepted']);self.assertFalse(result['retry_allowed'])
        self.assertNotIn(PATIENT,repr(result));self.assertEqual(calls,[1])
        with self.assertRaises(PermissionError):self.dispatch()
        self.assertEqual(calls,[1])
    def test_expiry_restart_foreign_and_substitution_fail_closed(self):
        self.capture();deadline,timer=self.timers[0]
        self.assertLessEqual(deadline,datetime_from_iso(self.f.offer['expires']))
        self.assertLessEqual(deadline,self.f.worker._authority._context.expires_at)
        with self.assertRaises(PermissionError):self.capture()
        with self.assertRaises(PermissionError):self.dispatch(operation_id='foreign')
        with self.assertRaises(PermissionError):self.dispatch(clinic_id='foreign')
        self.f.f.now=deadline;timer.fire();self.assertIsNone(self.handoff._entry)
        with self.assertRaises(PermissionError):self.dispatch()
        fresh=EphemeralRecipientHandoff(worker=self.f.worker,schedule_expiry=self.schedule,clock=lambda:self.f.f.now,enabled=True)
        with self.assertRaises(PermissionError):fresh.dispatch_once(clinic_id=CLINIC,event_id=self.f.f.source,operation_id=self.binding.intent.operation_id,send_env=self.send_env)
        self.assertNotIn('POST',self.f.calls)
    def test_failed_expiry_scheduler_discards_recipient(self):
        def failed(*args):raise RuntimeError('scheduler unavailable')
        self.handoff=EphemeralRecipientHandoff(worker=self.f.worker,schedule_expiry=failed,clock=lambda:self.f.f.now,enabled=True)
        with self.assertRaises(PermissionError):self.capture()
        self.assertIsNone(self.handoff._entry)

    def test_expired_session_rejects_capture(self):
        self.f.f.now=self.f.worker._authority._context.expires_at
        with self.assertRaises(PermissionError):self.capture()
        self.assertIsNone(self.handoff._entry)
    def test_other_process_drops_inherited_reference(self):
        self.capture();entry=self.handoff._entry
        with patch('nexus_adaptacao.family_ephemeral_recipient.os.getpid',return_value=-1):
            with self.assertRaises(PermissionError):self.dispatch()
        self.assertIsNone(self.handoff._entry);self.assertIsNone(entry['sender'])
        self.assertNotIn('POST',self.f.calls)
    def test_invalid_signature_or_foreign_sender_never_retained(self):
        with self.assertRaises(PermissionError):self.capture(signature='sha256='+'0'*64)
        other=self.make_raw('wamid.ephemeral.synthetic','NXS1.'+'a'*64,sender='5511000000002')
        sig='sha256='+hmac.new(SECRET,other,hashlib.sha256).hexdigest()
        with self.assertRaises(PermissionError):self.capture(raw=other,signature=sig)
        self.assertIsNone(self.handoff._entry)
    def test_signed_redelivery_recovers_only_staged_confirmation(self):
        self.handoff.recover_redelivery(raw=self.raw,clinic_id=CLINIC,digest_key=KEY,phone_id=PHONE,
            signature=self.signature,app_secret=SECRET,routes={CLINIC:PHONE})
        one,two,three=self.fake_send()
        with one,two,three:
            result=self.handoff.dispatch_pending_once(send_env=self.send_env)
        self.assertTrue(result['meta_accepted']);self.assertEqual(self.f.calls.count('POST'),1)
        with self.assertRaises(PermissionError):
            self.handoff.recover_redelivery(raw=self.raw,clinic_id=CLINIC,digest_key=KEY,phone_id=PHONE,
                signature=self.signature,app_secret=SECRET,routes={CLINIC:PHONE})
        self.assertEqual(self.f.calls.count('POST'),1)
    def test_redelivery_rejects_unknown_state_and_foreign_event(self):
        with closing(sqlite3.connect(self.f.f.path)) as db,db:
            db.execute("UPDATE nexus_family_calendar_writes SET state='unknown'")
        args=dict(raw=self.raw,clinic_id=CLINIC,digest_key=KEY,phone_id=PHONE,
            signature=self.signature,app_secret=SECRET,routes={CLINIC:PHONE})
        with self.assertRaises(PermissionError):self.handoff.recover_redelivery(**args)
        foreign=self.make_raw('wamid.foreign.synthetic','NXS1.'+'a'*64)
        args['raw']=foreign;args['signature']='sha256='+hmac.new(SECRET,foreign,hashlib.sha256).hexdigest()
        with self.assertRaises(PermissionError):self.handoff.recover_redelivery(**args)
        self.assertIsNone(self.handoff._entry);self.assertNotIn('POST',self.f.calls)
    def test_redelivery_rejects_revoked_consent_and_expired_session(self):
        args=dict(raw=self.raw,clinic_id=CLINIC,digest_key=KEY,phone_id=PHONE,
            signature=self.signature,app_secret=SECRET,routes={CLINIC:PHONE})
        with closing(sqlite3.connect(self.f.f.path)) as db,db:
            db.execute('UPDATE nexus_family_pilot_contacts SET consent_confirmed=0')
        with self.assertRaises(PermissionError):self.handoff.recover_redelivery(**args)
        with closing(sqlite3.connect(self.f.f.path)) as db,db:
            db.execute('UPDATE nexus_family_pilot_contacts SET consent_confirmed=1')
        self.f.f.now=self.f.worker._authority._context.expires_at
        with self.assertRaises(PermissionError):self.handoff.recover_redelivery(**args)
        self.assertIsNone(self.handoff._entry);self.assertNotIn('POST',self.f.calls)
    def test_session_or_contact_revocation_never_sends(self):
        self.capture();self.f.a.row[2]=True
        with patch('nexus_adaptacao.family_pilot_send_once.send_prepared_reply_once',side_effect=AssertionError('No send')):
            with self.assertRaises(PermissionError):self.dispatch()
        self.assertNotIn('POST',self.f.calls);self.assertIsNone(self.handoff._entry)
    def test_contact_revocation_before_dispatch_blocks_provider(self):
        self.capture()
        with closing(sqlite3.connect(self.f.f.path)) as db,db:
            db.execute('UPDATE nexus_family_pilot_contacts SET consent_confirmed=0')
        with patch('nexus_adaptacao.family_pilot_send_once.send_prepared_reply_once',side_effect=AssertionError('No send')):
            with self.assertRaises(PermissionError):self.dispatch()
        self.assertNotIn('POST',self.f.calls);self.assertIsNone(self.handoff._entry)
    def test_forged_operation_is_checked_against_committed_journal(self):
        meta=list(self.turn['_private_staged']);meta[3]='foreign-operation'
        self.capture(turn=self.turn|{'_private_staged':tuple(meta)})
        with self.assertRaises(PermissionError):self.dispatch(operation_id='foreign-operation')
        self.assertNotIn('POST',self.f.calls);self.assertIsNone(self.handoff._entry)
    def test_expiry_during_real_worker_prevents_meta_send(self):
        self.capture();deadline=self.timers[0][0];original=self.f.worker.run_once
        def delayed(**kwargs):
            result=original(**kwargs);self.f.f.now=deadline;return result
        with patch.object(self.f.worker,'run_once',side_effect=delayed),\
             patch('nexus_adaptacao.family_pilot_send_once.send_prepared_reply_once',side_effect=AssertionError('No send')):
            with self.assertRaises(PermissionError):self.dispatch()
        self.assertEqual(self.f.calls.count('POST'),1);self.assertIsNone(self.handoff._entry)
    def test_consent_revocation_after_create_prevents_meta_send(self):
        self.capture();original=self.f.worker.run_once
        def revoke(**kwargs):
            result=original(**kwargs)
            with closing(sqlite3.connect(self.f.f.path)) as db,db:
                db.execute('UPDATE nexus_family_pilot_contacts SET consent_confirmed=0')
            return result
        with patch.object(self.f.worker,'run_once',side_effect=revoke),\
             patch('nexus_adaptacao.family_pilot_send_once.send_prepared_reply_once',side_effect=AssertionError('No send')):
            with self.assertRaises(PermissionError):self.dispatch()
        self.assertEqual(self.f.calls.count('POST'),1);self.assertIsNone(self.handoff._entry)

    def test_signed_calendar_wsgi_without_queue_fails_closed_before_ingest(self):
        from types import SimpleNamespace
        from nexus_adaptacao.family_supervised_calendar_worker import SupervisedCalendarWorker
        from nexus_adaptacao.meta_webhook_application import application
        from test_family_pilot_calendar_gate import NOW
        import test_family_calendar_pilot_composition as flow_fixture
        g=flow_fixture.Tests('runTest');g.setUp();self.addCleanup(g.doCleanups)
        worker=object.__new__(SupervisedCalendarWorker);worker._composition=g.bridge
        worker._authority=SimpleNamespace(_binding=('op',g.g.clinic,'cal','sub','p','u'),
            _context=SimpleNamespace(expires_at=NOW+timedelta(hours=1)))
        callbacks=[]
        def schedule(deadline,callback):
            timer=Timer(callback);callbacks.append(timer);return timer
        handoff=EphemeralRecipientHandoff(worker=worker,schedule_expiry=schedule,clock=lambda:NOW,enabled=True)
        config={'NEXUS_META_PROBE_ENABLED':'1','NEXUS_META_APP_SECRET':SECRET.decode(),
            'NEXUS_META_CLINIC_PHONE_IDS_JSON':json.dumps({g.g.clinic:PHONE}),
            'NEXUS_META_FAMILY_PILOT_ENABLED':'1','NEXUS_META_EVENT_DIGEST_KEY':KEY.decode(),
            'NEXUS_META_TEST_PHONE_NUMBER_ID':PHONE,'NEXUS_META_POSTGRES_DSN':'postgresql://fixture'}
        def receive(raw):
            env={'PATH_INFO':'/webhooks/whatsapp','REQUEST_METHOD':'POST','QUERY_STRING':'',
                'CONTENT_TYPE':'application/json','CONTENT_LENGTH':str(len(raw)),'wsgi.input':io.BytesIO(raw),
                'HTTP_X_HUB_SIGNATURE_256':'sha256='+hmac.new(SECRET,raw,hashlib.sha256).hexdigest()}
            result={};g.g.conn=flow_fixture.gate.Connection(g.cur)
            with patch.dict(os.environ,config,clear=True),patch('nexus_adaptacao.google_service_scram_pg.connect_service',return_value=g.g.conn),\
                 patch('nexus_adaptacao.family_pilot_window.phase',return_value='open'):
                body=b''.join(application(env,lambda status,headers:result.update(status=status),
                    calendar_pilot=g.bridge,recipient_handoff=handoff))
            self.assertEqual((result['status'],body),('503 Service Unavailable',b'supervisor_required'))
            self.assertNotIn(PATIENT.encode(),body)
        with patch.object(SupervisedCalendarWorker,'run_once',side_effect=AssertionError('Worker cannot run in webhook')):
            receive(g.g.raw('2'))
            self.assertIsNone(handoff._entry);self.assertEqual(len(callbacks),0)
            self.assertFalse(g.cur.events);self.assertNotIn('POST',g.calls)


def datetime_from_iso(value):
    from datetime import datetime
    return datetime.fromisoformat(value)

if __name__=='__main__':unittest.main()

