"""Managed host/real journal+WRITE factory with synthetic encrypted DB and HTTP.
No real Gunicorn, PostgreSQL, Google or Meta is used.
"""
from contextlib import closing
from threading import Event,Thread
from datetime import datetime,timedelta
from types import SimpleNamespace
from unittest.mock import patch
import hashlib,hmac,io,json,os,re,sqlite3,unittest
import test_family_ephemeral_recipient as ephemeral
import test_family_operator_write_factory as writefixture
import test_family_supervised_renewal as renewal
from test_family_pilot_pg import PHONE,PATIENT,event
from test_family_pilot_offer_snapshot import KEY
from nexus_adaptacao import family_pilot_pg as pilot
from nexus_adaptacao.google_integration_runtime import GoogleIntegrationRuntime
from nexus_adaptacao.family_supervised_host import create_operator_supervised_host
from nexus_adaptacao.calendar_write_candidate import HttpResponse
from nexus_adaptacao.family_reserved_queue import QueueUnavailable
import gunicorn_meta_lab_conf as hooks

class Tests(unittest.TestCase):
    def setUp(self):
        # Rebuild the full synthetic READ/WRITE/HMAC chain under the tenant
        # accepted by the real receipt privilege guard; never stub that guard.
        for module in (renewal, renewal.authfixture, renewal.authfixture.fixture):
            clinic_patch=patch.object(module,'FIXTURE_CLINIC','nexus-piloto')
            clinic_patch.start();self.addCleanup(clinic_patch.stop)
        self.raw=self.raw_for('NXS1.'+'a'*64)
        parsed=pilot._parse(self.raw,phone_id=PHONE)
        self.x=writefixture.Tests('runTest')
        self.x.fixture_contact=pilot._digest(KEY,'family_contact','nexus-piloto',PATIENT)
        self.x.fixture_source=pilot._digest(KEY,'family_pilot_event','nexus-piloto',parsed['kind'],parsed['provider_id'],parsed.get('status',''))
        if getattr(self,'from_selection',False):self.x.skip_stage=True
        self.addCleanup(self.x.doCleanups);self.x.setUp()
        self.f=self.x.f
        self.raw=self.raw_for(pilot._offer_code(self.f.offer,'slot','confirm',KEY))
        with closing(sqlite3.connect(self.f.f.path)) as db,db:
            db.executescript('''CREATE TABLE nexus_family_reply_refs(clinic_id TEXT,provider_ref TEXT,event_digest TEXT,PRIMARY KEY(clinic_id,provider_ref),UNIQUE(clinic_id,event_digest));
                CREATE TABLE nexus_family_reply_receipts(clinic_id TEXT,provider_ref TEXT,provider_state TEXT,PRIMARY KEY(clinic_id,provider_ref,provider_state));''')
        self.env={'NEXUS_META_PROBE_ENABLED':'1','NEXUS_META_APP_SECRET':ephemeral.SECRET.decode(),
            'NEXUS_META_CLINIC_PHONE_IDS_JSON':json.dumps({'nexus-piloto':PHONE}),
            'NEXUS_META_FAMILY_PILOT_ENABLED':'1','NEXUS_META_EVENT_DIGEST_KEY':KEY.decode(),
            'NEXUS_META_TEST_PHONE_NUMBER_ID':PHONE,'NEXUS_META_POSTGRES_DSN':'postgresql://fixture',
            'NEXUS_META_FAMILY_PILOT_SEND_ENABLED':'1','NEXUS_META_FAMILY_SEND_APPROVED':'1',
            'NEXUS_FAMILY_SEND_ALLOWED_ROLE':'PAI','NEXUS_META_ACCESS_TOKEN':'fixture-token-not-real-'+'x'*32,
            'NEXUS_META_GRAPH_VERSION':'v24.0'}
        # Synthetic PostgreSQL catalogue only: execute the real privilege guard,
        # evaluate its requested column grants against an explicit fixture ACL.
        # This is not evidence of PostgreSQL ACL enforcement.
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
        catalogue_execute=renewal.Cursor.execute
        def catalogue(cur,sql,args=()):
            if sql.lstrip().startswith("SELECT current_user='nexus_pilot_runtime_v1'"):
                requested=re.findall(r"\('([^']+)','([^']+)','([^']+)'\)",sql)
                self.assertEqual(len(requested),23)
                cur.special=(all(item in self.reply_acl for item in requested),)
                return
            return catalogue_execute(cur,sql,args)
        catalogue_patch=patch.object(renewal.Cursor,'execute',catalogue)
        catalogue_patch.start();self.addCleanup(catalogue_patch.stop)
        runtime=GoogleIntegrationRuntime({},read_reader_factory=lambda _:None)
        self.host=create_operator_supervised_host(google_runtime=runtime,provider=self.f.provider,
            authority=self.f.authority,snapshot_reader=self.f.snapshot,policies=self.x.policies,vault=self.x.vault,
            transport_factory=self.x.factory._transport,clock=lambda:self.f.f.now,capacity=1,enabled=True)
        self.addCleanup(self.host.stop)
        self.worker=SimpleNamespace(wsgi=self.host,log=SimpleNamespace(warning=lambda *_:None))
        self.send=Event();self.send_count=[]
        class Opener:
            def open(inner,request,timeout):
                self.send_count.append(1);self.send.set();return ephemeral.Response()
        original=renewal.guard_sql
        def guard(cur,sql):
            if 'JOIN nexus_family_pilot_contacts c' in sql:return
            return original(cur,sql)
        self.patches=[patch.dict(os.environ,self.env,clear=True),
            patch('nexus_adaptacao.google_service_scram_pg.connect_service',side_effect=lambda *a,**k:self.f.connect()),
            patch('nexus_adaptacao.family_pilot_pg.require_runtime_schema',return_value=None),
            patch.object(renewal,'guard_sql',side_effect=guard),
            patch('urllib.request.build_opener',return_value=Opener())]
        for p in self.patches:p.start();self.addCleanup(p.stop)
    def raw_for(self,code,*,identity='wamid.host.synthetic',kind='button_reply'):
        data=json.loads(event(identity=identity,sender_id=PATIENT))
        msg=data['entry'][0]['changes'][0]['value']['messages'][0]
        msg.pop('text');msg['type']='interactive';msg['interactive']={'type':kind,kind:{'id':code}}
        return json.dumps(data,separators=(',',':')).encode()
    def receive(self,raw=None):
        raw=raw or self.raw;out={}
        e={'PATH_INFO':'/webhooks/whatsapp','REQUEST_METHOD':'POST','QUERY_STRING':'','CONTENT_TYPE':'application/json',
           'CONTENT_LENGTH':str(len(raw)),'wsgi.input':io.BytesIO(raw),
           'HTTP_X_HUB_SIGNATURE_256':'sha256='+hmac.new(ephemeral.SECRET,raw,hashlib.sha256).hexdigest()}
        response=self.host(e,lambda status,headers:out.update(status=status,headers=headers));return out,response
    def test_foreign_clinic_receipt_guard_blocks_before_sql(self):
        from nexus_adaptacao.family_pilot_receipts import require_reply_privileges
        class NoSQL:
            def execute(inner,*args,**kwargs):
                raise AssertionError('foreign tenant reached SQL')
        with self.assertRaises(PermissionError):
            require_reply_privileges(NoSQL(),clinic_id='foreign-clinic')
        self.assertEqual(self.send_count,[])

    def test_missing_reply_insert_grant_blocks_real_preflight(self):
        self.reply_acl.remove(('public.nexus_family_reply_refs','event_digest','INSERT'))
        from nexus_adaptacao.family_pilot_receipts import require_reply_privileges
        with self.f.connect() as conn,closing(conn.cursor()) as cur:
            with self.assertRaises(PermissionError):
                require_reply_privileges(cur,clinic_id='nexus-piloto')
        self.assertEqual(self.send_count,[])
        self.assertIsNone(self.host._thread)

    def test_lifecycle_wsgi_runs_once_after_iteration(self):
        hooks.post_worker_init(self.worker);thread=self.host._thread
        hooks.post_worker_init(self.worker);self.assertIs(thread,self.host._thread)
        out,response=self.receive();self.assertEqual(out['status'],'200 OK')
        self.assertNotIn('POST',self.f.calls);self.assertFalse(self.send.is_set())
        self.assertEqual(b''.join(response),b'ok');self.assertTrue(self.send.wait(2))
        self.assertTrue(self.host.stop(timeout=2));self.assertEqual(self.f.calls.count('POST'),1)
        self.assertEqual(self.send_count,[1]);hooks.worker_exit(None,self.worker)
        out,_=self.receive();self.assertEqual(out['status'],'503 Service Unavailable')
    def test_new_confirmation_ingests_commits_and_consumer_sends(self):
        with closing(sqlite3.connect(self.f.f.path)) as db,db:
            db.executescript('''DELETE FROM nexus_family_calendar_revalidations; DELETE FROM nexus_family_calendar_writes;
                DELETE FROM nexus_family_pilot_events; DELETE FROM nexus_family_pilot_bookings;
                ALTER TABLE nexus_family_pilot_sessions ADD COLUMN motive TEXT;
                ALTER TABLE nexus_family_pilot_sessions ADD COLUMN visit_kind TEXT;
                ALTER TABLE nexus_family_pilot_sessions ADD COLUMN exams TEXT;
                ALTER TABLE nexus_family_pilot_sessions ADD COLUMN exam_kind TEXT;
                ALTER TABLE nexus_family_pilot_bookings ADD COLUMN role TEXT;
                ALTER TABLE nexus_family_pilot_bookings ADD COLUMN motive TEXT;
                ALTER TABLE nexus_family_pilot_bookings ADD COLUMN visit_kind TEXT;
                ALTER TABLE nexus_family_pilot_bookings ADD COLUMN exams TEXT;
                ALTER TABLE nexus_family_pilot_bookings ADD COLUMN exam_kind TEXT;
                CREATE TABLE nexus_family_pilot_window(clinic_id TEXT,opens_at TEXT,closes_at TEXT);
                CREATE TABLE nexus_family_pilot_audit(clinic_id TEXT,event_digest TEXT,role TEXT,event_kind TEXT,outcome TEXT);''')
            db.execute("UPDATE nexus_family_pilot_sessions SET motive='fixture',visit_kind='first',exams='nao'")
            db.execute('INSERT INTO nexus_family_pilot_window VALUES(?,?,?)',('nexus-piloto',
                (self.f.f.now-timedelta(minutes=1)).isoformat(),(self.f.f.now+timedelta(minutes=2)).isoformat()))
        execute=renewal.Cursor.execute;fetch=renewal.Cursor.fetchone
        def translated(cur,sql,args=()):
            cur.window=sql.lstrip().startswith('SELECT opens_at,closes_at')
            cur.sender_payload=sql.lstrip().startswith('SELECT e.reply_text,e.delivery_state,e.reply_payload')
            if sql!='SELECT CLOCK_TIMESTAMP()':sql=sql.replace('CLOCK_TIMESTAMP()',"'"+self.f.f.now.isoformat()+"'")
            return execute(cur,sql.replace(' FOR SHARE','').replace('::timestamptz','').replace('::jsonb',''),args)
        def fetched(cur):
            row=fetch(cur)
            if row is not None and getattr(cur,'window',False):return tuple(datetime.fromisoformat(x) for x in row)
            if row is not None and getattr(cur,'sender_payload',False) and isinstance(row[2],str):return (row[0],row[1],json.loads(row[2]))
            return row
        with patch.object(renewal.Cursor,'execute',translated),patch.object(renewal.Cursor,'fetchone',fetched),\
             patch('nexus_adaptacao.family_pilot_window.phase',return_value='open'):
            hooks.post_worker_init(self.worker);out,response=self.receive();self.assertEqual(out['status'],'200 OK')
            self.assertEqual(self.f.state()[0],('staged',));self.assertNotIn('POST',self.f.calls)
            self.assertEqual(b''.join(response),b'ok');self.assertTrue(self.send.wait(2))
            self.assertTrue(self.host.stop(timeout=2));self.assertEqual(self.f.calls.count('POST'),1)
            self.assertEqual(self.send_count,[1])
    def test_worker_exit_and_full_queue_fail_closed(self):
        hooks.post_worker_init(self.worker);reservation=self.host._queue.reserve()
        out,response=self.receive();self.assertEqual(out['status'],'503 Service Unavailable');self.assertEqual(b''.join(response),b'reconciliation_required')
        self.host._queue.cancel(reservation);hooks.worker_exit(None,self.worker)
        out,_=self.receive();self.assertEqual(out['status'],'503 Service Unavailable')
        self.assertNotIn('POST',self.f.calls)
    def test_bootstrap_requires_explicit_enable_and_protected_inputs(self):
        from nexus_adaptacao.family_supervised_host import create_supervised_host
        runtime=GoogleIntegrationRuntime({},read_reader_factory=lambda _:None)
        with self.assertRaises(ValueError):
            create_supervised_host(google_runtime=runtime,worker=self.f.worker,
                clock=lambda:self.f.f.now,capacity=1)
        with self.assertRaises(TypeError):create_operator_supervised_host(enabled=True)
        self.assertIsNone(self.host._thread)
    def test_expired_session_never_starts(self):
        self.f.f.now=self.f.authority._context.expires_at
        with self.assertRaises(Exception):hooks.post_worker_init(self.worker)
        self.assertIsNone(self.host._thread);self.assertNotIn('POST',self.f.calls)
    def test_missing_write_permission_prevents_start(self):
        self.x.policy[4]=False
        with self.assertRaises(Exception):hooks.post_worker_init(self.worker)
        self.assertIsNone(self.host._thread);self.assertNotIn('POST',self.f.calls)
    def test_unknown_write_never_sends_or_retries(self):
        def transport_factory(grant):
            def transport(request):
                self.f.calls.append(request.method)
                if request.method=='GET':return HttpResponse(404)
                raise TimeoutError('synthetic unknown')
            return transport
        self.host._worker._composition._adapter._candidate._transport=transport_factory
        hooks.post_worker_init(self.worker);out,response=self.receive();self.assertEqual(out['status'],'200 OK')
        self.assertEqual(b''.join(response),b'ok')
        # Wait for the concrete journal result with a bounded sequence of DB reads.
        observed=Event()
        for _ in range(100):
            with closing(sqlite3.connect(self.f.f.path)) as db:
                state=db.execute('SELECT state FROM nexus_family_calendar_writes').fetchone()[0]
            if state=='unknown':break
            observed.wait(.01)
        self.assertEqual(state,'unknown');self.assertTrue(self.host.stop(timeout=2))
        self.assertEqual(self.f.calls.count('POST'),1);self.assertEqual(self.send_count,[])
    def test_shutdown_during_inflight_write_prevents_meta(self):
        begun=Event();release=Event()
        self.addCleanup(release.set)
        def transport_factory(grant):
            def transport(request):
                self.f.calls.append(request.method)
                if request.method=='GET':return HttpResponse(404)
                begun.set();release.wait(2)
                body=dict(request.body);body['etag']='"fixture"';return HttpResponse(201,body)
            return transport
        self.host._worker._composition._adapter._candidate._transport=transport_factory
        hooks.post_worker_init(self.worker);out,response=self.receive();self.assertEqual(out['status'],'200 OK')
        self.assertEqual(b''.join(response),b'ok');self.assertTrue(begun.wait(2))
        self.assertFalse(self.host.stop(timeout=.01));release.set();self.host._thread.join(2)
        self.assertFalse(self.host._thread.is_alive());self.assertEqual(self.send_count,[])
        self.assertEqual(self.f.calls.count('POST'),1)
    def test_session_expires_after_response_body_before_release(self):
        hooks.post_worker_init(self.worker);out,response=self.receive();self.assertEqual(out['status'],'200 OK')
        self.assertEqual(next(response),b'ok')
        self.f.f.now=self.f.authority._context.expires_at
        observed=Event();original=self.host._handoff.dispatch_once
        def spy(**kwargs):
            observed.set();return original(**kwargs)
        with patch.object(self.host._handoff,'dispatch_once',side_effect=spy):
            self.assertEqual(b''.join(response),b'');self.assertTrue(observed.wait(2))
            self.assertTrue(self.host.stop(timeout=2))
        self.assertNotIn('POST',self.f.calls);self.assertEqual(self.send_count,[])
    def test_timer_runs_independently_and_cancel_is_nonblocking(self):
        hooks.post_worker_init(self.worker);expired=Event()
        timer=self.host._schedule(self.f.f.now+timedelta(milliseconds=30),expired.set)
        self.assertTrue(expired.wait(1));timer.cancel()
        self.assertTrue(self.host.stop(timeout=2))
    def test_expiry_after_get_blocks_create(self):
        seen=Event()
        def transport_factory(grant):
            def transport(request):
                self.f.calls.append(request.method)
                if request.method=='GET':
                    self.f.f.now+=timedelta(seconds=61);seen.set();return HttpResponse(404)
                raise AssertionError('expired CREATE')
            return transport
        self.host._worker._composition._adapter._candidate._transport=transport_factory
        hooks.post_worker_init(self.worker);out,response=self.receive();self.assertEqual(out['status'],'200 OK')
        self.assertEqual(b''.join(response),b'ok');self.assertTrue(seen.wait(2))
        self.assertTrue(self.host.stop(timeout=2));self.assertNotIn('POST',self.f.calls);self.assertEqual(self.send_count,[])
    def test_stop_is_bounded_while_startup_validation_waits(self):
        begun=Event();release=Event();finished=Event();self.addCleanup(release.set)
        original=self.host._worker._composition._adapter._candidate.check_ready
        def check():begun.set();release.wait(2);return original()
        def start():
            try:hooks.post_worker_init(self.worker)
            except Exception:pass
            finally:finished.set()
        with patch.object(self.host._worker._composition._adapter._candidate,'check_ready',side_effect=check):
            starter=Thread(target=start);starter.start();self.assertTrue(begun.wait(1))
            self.assertTrue(self.host.stop(timeout=.01));release.set();self.assertTrue(finished.wait(1));starter.join(1)
        self.assertIsNone(self.host._thread);self.assertNotIn('POST',self.f.calls)
    def test_task_exception_does_not_stop_consumer_or_claim_success(self):
        hooks.post_worker_init(self.worker);first=Event();second=Event()
        ticket=self.host._queue.reserve()
        def failed():first.set();raise RuntimeError('synthetic')
        self.host._queue.publish(ticket,failed,lambda:None);self.host._queue.release(ticket)
        self.assertTrue(first.wait(1));ticket=self.host._queue.reserve()
        self.host._queue.publish(ticket,second.set,lambda:None);self.host._queue.release(ticket)
        self.assertTrue(second.wait(1));self.assertTrue(self.host.stop(timeout=2));self.assertEqual(self.send_count,[])

class SelectionFlow(unittest.TestCase):
    def setUp(self):
        self.t=Tests('runTest');self.t.from_selection=True;self.addCleanup(self.t.doCleanups);self.t.setUp()
        self.f=self.t.f;self.t.env['NEXUS_META_FAMILY_INTERACTIVE_BUTTONS_ENABLED']='1'
        # Previous fixture prepared initial occupancy only. Reset its recorded
        # selection; the public WSGI below must commit the actual selection.
        offer=dict(self.f.offer);offer.pop('selected_at',None);self.offer=offer
        with closing(sqlite3.connect(self.f.f.path)) as db,db:
            db.executescript('''DELETE FROM nexus_family_calendar_selections; DELETE FROM nexus_family_calendar_revalidations;
                ALTER TABLE nexus_family_pilot_sessions ADD COLUMN motive TEXT;
                ALTER TABLE nexus_family_pilot_sessions ADD COLUMN visit_kind TEXT;
                ALTER TABLE nexus_family_pilot_sessions ADD COLUMN exams TEXT;
                ALTER TABLE nexus_family_pilot_sessions ADD COLUMN exam_kind TEXT;
                ALTER TABLE nexus_family_pilot_bookings ADD COLUMN role TEXT;
                ALTER TABLE nexus_family_pilot_bookings ADD COLUMN motive TEXT;
                ALTER TABLE nexus_family_pilot_bookings ADD COLUMN visit_kind TEXT;
                ALTER TABLE nexus_family_pilot_bookings ADD COLUMN exams TEXT;
                ALTER TABLE nexus_family_pilot_bookings ADD COLUMN exam_kind TEXT;
                CREATE TABLE nexus_family_pilot_window(clinic_id TEXT,opens_at TEXT,closes_at TEXT);
                CREATE TABLE nexus_family_pilot_audit(clinic_id TEXT,event_digest TEXT,role TEXT,event_kind TEXT,outcome TEXT);''')
            db.execute("UPDATE nexus_family_pilot_sessions SET stage='slots',selected_slot=NULL,motive='fixture',visit_kind='first',exams='nao',offer_snapshot=?",(json.dumps(offer,sort_keys=True,separators=(',',':')),))
            db.execute('INSERT INTO nexus_family_pilot_window VALUES(?,?,?)',('nexus-piloto',
                (self.f.f.now-timedelta(minutes=1)).isoformat(),(self.f.f.now+timedelta(minutes=2)).isoformat()))
        execute=renewal.Cursor.execute;fetch=renewal.Cursor.fetchone
        def translated(cur,sql,args=()):
            cur.window=sql.lstrip().startswith('SELECT opens_at,closes_at')
            cur.sender_payload=sql.lstrip().startswith('SELECT e.reply_text,e.delivery_state,e.reply_payload')
            if sql!='SELECT CLOCK_TIMESTAMP()':sql=sql.replace('CLOCK_TIMESTAMP()',"'"+self.f.f.now.isoformat()+"'")
            return execute(cur,sql.replace(' FOR SHARE','').replace('::timestamptz','').replace('::jsonb',''),args)
        def fetched(cur):
            row=fetch(cur)
            if row is not None and getattr(cur,'window',False):return tuple(datetime.fromisoformat(x) for x in row)
            if row is not None and getattr(cur,'sender_payload',False) and isinstance(row[2],str):return (row[0],row[1],json.loads(row[2]))
            return row
        self.patches=[patch.object(renewal.Cursor,'execute',translated),patch.object(renewal.Cursor,'fetchone',fetched),
                      patch('nexus_adaptacao.family_pilot_window.phase',return_value='open')]
        for p in self.patches:p.start();self.addCleanup(p.stop)
        # setUp patched os.environ before updating env; update the synthetic flag.
        os.environ['NEXUS_META_FAMILY_INTERACTIVE_BUTTONS_ENABLED']='1'
    def test_first_confirmation_immediately_after_prompt_needs_no_retry(self):
        raw=self.t.raw_for(pilot._offer_code(self.offer,'slot','select',KEY),identity='wamid.select.synthetic',kind='list_reply')
        hooks.post_worker_init(self.t.worker);out,response=self.t.receive(raw)
        self.assertEqual(out['status'],'200 OK');self.assertEqual(self.t.send_count,[])
        self.f.f.now+=timedelta(seconds=1);self.assertEqual(b''.join(response),b'ok')
        self.assertTrue(self.t.send.wait(2));self.assertEqual(len(self.t.send_count),1)
        out,response=self.t.receive();self.assertEqual(out['status'],'200 OK');self.assertEqual(b''.join(response),b'ok')
        done=Event()
        for _ in range(100):
            if self.f.calls.count('POST')==1 and len(self.t.send_count)==2:break
            done.wait(.01)
        self.assertEqual(self.f.calls.count('POST'),1);self.assertEqual(len(self.t.send_count),2)

    def test_selection_then_renewal_then_confirmation(self):
        worker=self.t.host._worker;entered=Event();release=Event();finished=Event()
        self.addCleanup(release.set);original=worker.refresh_after_selection
        def wait_then_refresh(**kwargs):
            entered.set();release.wait(2)
            try:return original(**kwargs)
            finally:finished.set()
        code=pilot._offer_code(self.offer,'slot','select',KEY)
        raw=self.t.raw_for(code,identity='wamid.select.synthetic',kind='list_reply')
        with patch.object(worker,'refresh_after_selection',side_effect=wait_then_refresh):
            hooks.post_worker_init(self.t.worker);before=self.f.calls.count('READ')
            out,response=self.t.receive(raw);self.assertEqual(out['status'],'200 OK')
            self.assertEqual(self.f.calls.count('READ'),before)
            self.assertEqual(self.t.send_count,[])
            # Move the synthetic clock past the committed selection timestamp.
            self.f.f.now+=timedelta(seconds=1)
            self.assertEqual(b''.join(response),b'ok');self.assertTrue(entered.wait(2))
            self.assertEqual(self.t.send_count,[])
            early,early_response=self.t.receive();self.assertEqual(early['status'],'503 Service Unavailable')
            self.assertFalse(any(k.lower()=='retry-after' for k,_ in early['headers']))
            self.assertNotIn('POST',self.f.calls);self.assertEqual(b''.join(early_response),b'inbox_unavailable')
            from nexus_adaptacao.family_calendar_provider_pg import _Scope
            from nexus_adaptacao.google_readonly import CalendarReadOnlyError
            with patch.object(_Scope,'options',side_effect=CalendarReadOnlyError('synthetic stale evidence')):
                stale,stale_response=self.t.receive()
            self.assertEqual(stale['status'],'503 Service Unavailable')
            self.assertFalse(any(k.lower()=='retry-after' for k,_ in stale['headers']))
            self.assertEqual(b''.join(stale_response),b'inbox_unavailable');self.assertNotIn('POST',self.f.calls)
            release.set();self.assertTrue(finished.wait(2));self.assertTrue(self.t.send.wait(2))
        out,response=self.t.receive();self.assertEqual(out['status'],'200 OK')
        self.assertEqual(b''.join(response),b'ok')
        # Selection prompt may have been delivered earlier; wait for confirmed write.
        done=Event()
        for _ in range(100):
            if self.f.calls.count('POST')==1 and len(self.t.send_count)>=2:break
            done.wait(.01)
        self.assertEqual(self.f.calls.count('POST'),1);self.assertEqual(len(self.t.send_count),2)
        self.assertTrue(self.t.host.stop(timeout=2))

    def test_busy_after_selection_never_sends_confirmation_prompt(self):
        worker=self.t.host._worker;finished=Event();original=worker.selection_prompt
        def checked(**kwargs):
            try:return original(**kwargs)
            finally:finished.set()
        raw=self.t.raw_for(pilot._offer_code(self.offer,'slot','select',KEY),identity='wamid.select.synthetic',kind='list_reply')
        with patch.object(worker,'selection_prompt',side_effect=checked):
            hooks.post_worker_init(self.t.worker);out,response=self.t.receive(raw)
            self.assertEqual(out['status'],'200 OK');self.f.busy=True;self.f.f.now+=timedelta(seconds=1)
            self.assertEqual(b''.join(response),b'ok');self.assertTrue(finished.wait(2))
        self.assertEqual(self.t.send_count,[]);self.assertNotIn('POST',self.f.calls)
        with closing(sqlite3.connect(self.f.f.path)) as db:
            self.assertEqual(db.execute('SELECT delivery_state FROM nexus_family_pilot_events').fetchone(),('none',))

    def test_uncertain_read_holds_prompt_and_signed_replay_sends_once(self):
        worker=self.t.host._worker;finished=Event();original=worker.refresh_after_selection
        def observed(**kwargs):
            try:return original(**kwargs)
            finally:finished.set()
        raw=self.t.raw_for(pilot._offer_code(self.offer,'slot','select',KEY),identity='wamid.select.synthetic',kind='list_reply')
        hooks.post_worker_init(self.t.worker)
        with patch.object(worker,'refresh_after_selection',side_effect=observed),\
             patch.object(self.f.a.reader,'_page',side_effect=TimeoutError('synthetic read unknown')):
            out,response=self.t.receive(raw);self.assertEqual(out['status'],'200 OK');self.f.f.now+=timedelta(seconds=1)
            self.assertEqual(b''.join(response),b'ok');self.assertTrue(finished.wait(2))
        self.assertEqual(self.t.send_count,[])
        with closing(sqlite3.connect(self.f.f.path)) as db:
            self.assertEqual(db.execute('SELECT delivery_state FROM nexus_family_pilot_events').fetchone(),('none',))
        self.f.f.now+=timedelta(seconds=1);out,response=self.t.receive(raw)
        self.assertEqual(out['status'],'200 OK');self.assertEqual(b''.join(response),b'ok');self.assertTrue(self.t.send.wait(2))
        # After the sender claim, another replay cannot claim a second prompt.
        done=Event()
        for _ in range(100):
            with closing(sqlite3.connect(self.f.f.path)) as db:
                state=db.execute('SELECT delivery_state FROM nexus_family_pilot_events').fetchone()[0]
            if state in ('accepted','unknown'):break
            done.wait(.01)
        out,response=self.t.receive(raw);self.assertEqual(out['status'],'503 Service Unavailable')
        self.assertEqual(b''.join(response),b'reconciliation_required');self.assertEqual(len(self.t.send_count),1)

    def test_uncertain_prompt_send_is_never_retried(self):
        attempted=Event();calls=[]
        class Broken:
            def open(self,request,timeout):calls.append(1);attempted.set();raise OSError('synthetic unknown')
        raw=self.t.raw_for(pilot._offer_code(self.offer,'slot','select',KEY),identity='wamid.select.synthetic',kind='list_reply')
        hooks.post_worker_init(self.t.worker)
        with patch('urllib.request.build_opener',return_value=Broken()):
            out,response=self.t.receive(raw);self.assertEqual(out['status'],'200 OK');self.f.f.now+=timedelta(seconds=1)
            self.assertEqual(b''.join(response),b'ok');self.assertTrue(attempted.wait(2))
            done=Event()
            for _ in range(100):
                with closing(sqlite3.connect(self.f.f.path)) as db:
                    state=db.execute('SELECT delivery_state FROM nexus_family_pilot_events').fetchone()[0]
                if state=='unknown':break
                done.wait(.01)
            self.assertEqual(state,'unknown')
            out,response=self.t.receive(raw);self.assertEqual(out['status'],'503 Service Unavailable')
            self.assertEqual(b''.join(response),b'reconciliation_required')
        self.assertEqual(calls,[1]);self.assertNotIn('POST',self.f.calls)

    def test_changed_selection_or_expiry_prevents_refresh_and_create(self):
        worker=self.t.host._worker;entered=Event();release=Event();finished=Event();failed=[]
        self.addCleanup(release.set);original=worker.refresh_after_selection
        def wait_then_refresh(**kwargs):
            entered.set();release.wait(2)
            try:return original(**kwargs)
            except Exception:failed.append(True);raise
            finally:finished.set()
        raw=self.t.raw_for(pilot._offer_code(self.offer,'slot','select',KEY),identity='wamid.select.synthetic',kind='list_reply')
        with patch.object(worker,'refresh_after_selection',side_effect=wait_then_refresh):
            hooks.post_worker_init(self.t.worker);out,response=self.t.receive(raw)
            self.assertEqual(out['status'],'200 OK');self.f.f.now+=timedelta(seconds=1)
            self.assertEqual(b''.join(response),b'ok');self.assertTrue(entered.wait(2))
            with closing(sqlite3.connect(self.f.f.path)) as db,db:
                db.execute("UPDATE nexus_family_pilot_sessions SET selected_slot='foreign'")
            release.set();self.assertTrue(finished.wait(2))
        self.assertEqual(failed,[True]);self.assertEqual(self.t.send_count,[]);out,response=self.t.receive()
        self.assertEqual(b''.join(response),b'ok');self.assertNotIn('POST',self.f.calls)
        with closing(sqlite3.connect(self.f.f.path)) as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM nexus_family_calendar_writes').fetchone(),(0,))

    def test_expired_selection_does_not_refresh_or_create(self):
        worker=self.t.host._worker;entered=Event();release=Event();finished=Event();failed=[]
        self.addCleanup(release.set);original=worker.refresh_after_selection
        def wait_then_refresh(**kwargs):
            entered.set();release.wait(2)
            try:return original(**kwargs)
            except Exception:failed.append(True);raise
            finally:finished.set()
        raw=self.t.raw_for(pilot._offer_code(self.offer,'slot','select',KEY),identity='wamid.select.synthetic',kind='list_reply')
        with patch.object(worker,'refresh_after_selection',side_effect=wait_then_refresh):
            hooks.post_worker_init(self.t.worker);out,response=self.t.receive(raw)
            self.assertEqual(out['status'],'200 OK');self.assertEqual(b''.join(response),b'ok');self.assertTrue(entered.wait(2))
            self.f.f.now=datetime.fromisoformat(self.offer['expires']);release.set();self.assertTrue(finished.wait(2))
        self.assertEqual(failed,[True]);self.assertEqual(self.t.send_count,[]);self.assertNotIn('POST',self.f.calls)

    def test_selection_replay_after_publication_failure_recovers(self):
        worker=self.t.host._worker;finished=Event();errors=[];original=worker.refresh_after_selection
        def refresh(**kwargs):
            try:return original(**kwargs)
            except Exception:errors.append(True);raise
            finally:finished.set()
        raw=self.t.raw_for(pilot._offer_code(self.offer,'slot','select',KEY),identity='wamid.select.synthetic',kind='list_reply')
        with patch.object(worker,'refresh_after_selection',side_effect=refresh):
            hooks.post_worker_init(self.t.worker)
            with patch.object(self.t.host._queue,'publish',side_effect=RuntimeError('fixture publish')):
                out,response=self.t.receive(raw)
            self.assertEqual(out['status'],'503 Service Unavailable');self.assertEqual(b''.join(response),b'reconciliation_required')
            self.f.f.now+=timedelta(seconds=1);out,response=self.t.receive(raw)
            self.assertEqual(out['status'],'200 OK');self.assertEqual(b''.join(response),b'ok')
            self.assertTrue(finished.wait(2));self.assertEqual(errors,[]);self.assertTrue(self.t.send.wait(2))
        self.assertEqual(len(self.t.send_count),1);self.assertNotIn('POST',self.f.calls)

    def test_shutdown_during_read_does_not_persist_new_evidence(self):
        entered=Event();release=Event();self.addCleanup(release.set)
        page=self.f.a.reader._page
        def blocked(*args):entered.set();release.wait(2);return page(*args)
        raw=self.t.raw_for(pilot._offer_code(self.offer,'slot','select',KEY),identity='wamid.select.synthetic',kind='list_reply')
        with closing(sqlite3.connect(self.f.f.path)) as db:
            before=db.execute('SELECT COUNT(*) FROM nexus_family_calendar_evidence').fetchone()[0]
        with patch.object(self.f.a.reader,'_page',side_effect=blocked):
            hooks.post_worker_init(self.t.worker);out,response=self.t.receive(raw)
            self.assertEqual(out['status'],'200 OK');self.f.f.now+=timedelta(seconds=1)
            self.assertEqual(b''.join(response),b'ok');self.assertTrue(entered.wait(2))
            self.assertFalse(self.t.host.stop(timeout=.01));release.set();self.t.host._thread.join(2)
        with closing(sqlite3.connect(self.f.f.path)) as db:
            after=db.execute('SELECT COUNT(*) FROM nexus_family_calendar_evidence').fetchone()[0]
        self.assertEqual(after,before);self.assertNotIn('POST',self.f.calls)
