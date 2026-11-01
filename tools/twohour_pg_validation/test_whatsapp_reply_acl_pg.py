"""Four new PG16.15 cases: actual restricted sender + fake HTTP only.
Never launches a server or invokes real Meta/Google/Render. Fixed local fixture.
"""
import sys,os,json,hmac,hashlib,threading,unittest
from pathlib import Path
from unittest.mock import patch
from contextlib import contextmanager
import psycopg
from psycopg import sql
ROOT=Path(__file__).resolve().parents[2];HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT/'nexus_integrado'))
from test_activation_acl_pg import acknowledge,validate,conn,owner,runtime,DSN,ROLE,OWNER,ident
from nexus_adaptacao import family_pilot_pg as pilot,family_contacts_pg as contacts
from nexus_adaptacao import family_pilot_receipts as receipts,family_pilot_send_once as sender_module
from nexus_adaptacao import google_service_scram_pg as service
from nexus_adaptacao.integration_envelope import inspect_signed_webhook
CLINIC='nexus-piloto';SENDER='5511999999999';KEY='f'*32;SECRET=b's'*32
PHONE='1368227223044885';PROVIDER='wamid.fixture-reply-001';EVENT='a'*64
URI='postgresql://nexus_pilot_runtime_v1:fixture-local-only@127.0.0.1:55449/nexus_test?hostaddr=127.0.0.1&connect_timeout=5&sslmode=disable&options='
ACL=HERE/'activation/REPLY_REFS_ACL_REVIEW_ONLY.sql'
TABLES=('public.nexus_family_pilot_contacts','public.nexus_family_pilot_events','public.nexus_family_reply_refs','public.nexus_family_reply_receipts')
ENV={k:'1' for k in ('NEXUS_META_FAMILY_PILOT_ENABLED','NEXUS_META_FAMILY_PILOT_SEND_ENABLED','NEXUS_META_FAMILY_SEND_APPROVED')}
ENV.update(NEXUS_FAMILY_SEND_ALLOWED_ROLE='PAI',NEXUS_META_TEST_PHONE_NUMBER_ID=PHONE,NEXUS_META_EVENT_DIGEST_KEY=KEY,NEXUS_META_ACCESS_TOKEN='fixture-not-a-real-token-'+'x'*32,NEXUS_META_GRAPH_VERSION='v24.0',NEXUS_META_POSTGRES_DSN=URI)

def reset():
    acknowledge()
    with conn() as c:
        validate(c)
        for role in (OWNER,ROLE):
            if not c.execute('SELECT 1 FROM pg_roles WHERE rolname=%s',(role,)).fetchone():
                c.execute(sql.SQL("CREATE ROLE {} LOGIN PASSWORD 'fixture-local-only' NOSUPERUSER NOBYPASSRLS NOCREATEROLE NOCREATEDB").format(sql.Identifier(role)))
        c.execute('DROP SCHEMA public CASCADE;CREATE SCHEMA public AUTHORIZATION fixture_private_owner')
    with owner() as c:
        validate(c,OWNER)
        c.execute(contacts._SCHEMA);c.execute(pilot._EVENTS_SQL)
        for ddl in receipts._SCHEMA:c.execute(ddl)
        c.execute('GRANT USAGE ON SCHEMA public TO nexus_pilot_runtime_v1')
        baseline=json.loads((HERE/'activation/BASELINE_ACL_FIXTURE.json').read_text())
        for table in TABLES:
            privileges=baseline['table'][table]
            c.execute(sql.SQL('GRANT {} ON {} TO {}').format(sql.SQL(','.join(privileges)),ident(table),sql.Identifier(ROLE)))
        for name,privileges in baseline['column'].items():
            table,column=name.rsplit('.',1)
            if table not in TABLES:continue
            for privilege in privileges:c.execute(sql.SQL('GRANT {} ({}) ON {} TO {}').format(sql.SQL(privilege),sql.Identifier(column),ident(table),sql.Identifier(ROLE)))

def rendered_acl(commit):
    text=ACL.read_text()
    changes={"'nexus_whatsapp_test_inbox'":"'nexus_test'","'nexus_whatsapp_test_inbox_user'":"'fixture_private_owner'","OR session_user<>current_user OR NOT COALESCE((SELECT ssl FROM pg_stat_ssl WHERE pid=pg_backend_pid()),false)":"OR session_user<>current_user OR current_setting('server_version_num')::int<>160015"}
    for old,new in changes.items():assert old in text; text=text.replace(old,new)
    assert "clinic_id='nexus-piloto'" in text and text.rstrip().endswith('ROLLBACK;')
    if commit:
        index=text.rfind('ROLLBACK;');text=text[:index]+'COMMIT;'+text[index+len('ROLLBACK;'):]
    return text

def apply_acl(commit=True):
    acknowledge()
    with owner() as c:
        validate(c,OWNER);c.commit();c.autocommit=True;c.execute(rendered_acl(commit))

def contact(clinic=CLINIC):return hmac.new(KEY.encode(),('family_contact\0'+clinic+'\0'+SENDER).encode(),hashlib.sha256).hexdigest()
def seed(event=EVENT,clinic=CLINIC,state='queued'):
    with owner() as c:
        c.execute('INSERT INTO nexus_family_pilot_contacts(clinic_id,role,contact_digest,consent_confirmed) VALUES(%s,\'PAI\',%s,TRUE) ON CONFLICT DO NOTHING',(clinic,contact(clinic)))
        c.execute('INSERT INTO nexus_family_pilot_events(clinic_id,event_digest,sender_digest,reply_text,delivery_state) VALUES(%s,%s,%s,%s,%s)',(clinic,event,contact(clinic),'Resposta ficticia para teste isolado',state))
def state(event=EVENT,clinic=CLINIC):
    with owner() as c:return c.execute('SELECT delivery_state FROM nexus_family_pilot_events WHERE clinic_id=%s AND event_digest=%s',(clinic,event)).fetchone()[0]
def snapshot():
    with owner() as c:
        return (c.execute("SELECT relrowsecurity,relforcerowsecurity,relacl::text FROM pg_class WHERE oid='public.nexus_family_reply_refs'::regclass").fetchone(),c.execute("SELECT attname,attacl::text FROM pg_attribute WHERE attrelid='public.nexus_family_reply_refs'::regclass AND attnum>0 ORDER BY attnum").fetchall(),c.execute("SELECT policyname,cmd,qual,with_check FROM pg_policies WHERE schemaname='public' AND tablename='nexus_family_reply_refs' ORDER BY policyname").fetchall())

class FakeHTTP:
    def __init__(self,event=EVENT,clinic=CLINIC,uncertain=False):self.event=event;self.clinic=clinic;self.uncertain=uncertain;self.calls=0;self.lock=threading.Lock()
    def open(self,req,timeout):
        with self.lock:self.calls+=1
        assert req.get_method()=='POST' and timeout==10
        assert state(self.event,self.clinic)=='attempted','Claim must be committed BEFORE fake HTTP'
        if self.uncertain:raise TimeoutError('Synthetic uncertain send; no external request')
        class Response:
            status=200
            def __enter__(self):return self
            def __exit__(self,*args):pass
            def read(self,limit):return json.dumps({'messages':[{'id':PROVIDER}]}).encode()
        return Response()

@contextmanager
def actual_sender_io(http,pids=None):
    def connect(uri,**kwargs):
        assert uri==URI
        c=psycopg.connect(DSN,user=ROLE,**kwargs)
        if pids is not None:pids.append(c.info.backend_pid)
        return c
    with patch.object(service,'connect_service',side_effect=connect),patch.object(sender_module.urllib.request,'build_opener',return_value=http):yield

def send(event=EVENT,clinic=CLINIC):return sender_module.send_prepared_reply_once(dict(ENV),clinic_id=clinic,sender=SENDER,event_digest=event)

class WhatsAppReplyACLPG(unittest.TestCase):
    def setUp(self):reset();seed()
    def test_01_missing_baseline_and_review_rollback_deny_without_claim_or_http(self):
        http=FakeHTTP();before=snapshot()
        with actual_sender_io(http):
            with self.assertRaises(PermissionError):send()
        self.assertEqual(http.calls,0);self.assertEqual(state(),'queued')
        apply_acl(commit=False);self.assertEqual(snapshot(),before)
        with actual_sender_io(http):
            with self.assertRaises(PermissionError):send()
        self.assertEqual(http.calls,0);self.assertEqual(state(),'queued')
    def test_02_actual_restricted_sender_correlates_and_signed_status_persists(self):
        apply_acl();http=FakeHTTP()
        with actual_sender_io(http):result=send()
        self.assertTrue(result['meta_accepted']);self.assertTrue(result['receipt_link_persisted']);self.assertFalse(result['delivery_confirmed']);self.assertFalse(result['retry_allowed'])
        self.assertEqual(http.calls,1);self.assertEqual(state(),'accepted')
        raw=json.dumps({'object':'whatsapp_business_account','entry':[{'changes':[{'field':'messages','value':{'messaging_product':'whatsapp','metadata':{'phone_number_id':PHONE},'statuses':[{'recipient_id':SENDER,'id':PROVIDER,'status':'delivered'}]}}]}]}).encode()
        signature='sha256='+hmac.new(SECRET,raw,hashlib.sha256).hexdigest()
        route=inspect_signed_webhook(raw,signature,app_secret=SECRET,clinic_phone_ids={CLINIC:PHONE});self.assertTrue(route['signature_verified'])
        event=pilot._parse(raw,phone_id=PHONE)
        with runtime() as c:
            observed=receipts.record_verified_receipt(c.cursor(),provider_state=event['status'],clinic_id=route['clinic_id'],phone_id=PHONE,sender_digest=contact(),provider_id=event['provider_id'],digest_key=KEY.encode())
            self.assertTrue(observed['delivery_confirmed']);self.assertEqual(observed['event_digest'],EVENT)
            self.assertEqual(c.execute('SELECT count(*) FROM nexus_family_reply_refs').fetchone(),(1,))
            self.assertEqual(c.execute('SELECT count(*) FROM nexus_family_reply_receipts').fetchone(),(1,))
        with actual_sender_io(http):
            with self.assertRaises(PermissionError):send()
        self.assertEqual(http.calls,1)
    def test_03_scope_attempted_state_and_append_only_narrow_acl(self):
        apply_acl();seed('b'*64,'foreign-clinic','attempted')
        for clinic,event in ((CLINIC,EVENT),('foreign-clinic','b'*64)):
            with self.subTest(clinic=clinic),self.assertRaises(psycopg.errors.InsufficientPrivilege):
                with runtime() as c:c.execute('INSERT INTO nexus_family_reply_refs(clinic_id,provider_ref,event_digest) VALUES(%s,%s,%s)',(clinic,'f'*64,event))
        with runtime() as c:
            self.assertFalse(c.execute("SELECT has_table_privilege(current_user,'nexus_family_reply_refs','INSERT')").fetchone()[0])
            self.assertEqual(c.execute("SELECT attname FROM pg_attribute WHERE attrelid='nexus_family_reply_refs'::regclass AND attnum>0 AND has_column_privilege(current_user,attrelid,attnum,'INSERT') ORDER BY attname").fetchall(),[('clinic_id',),('event_digest',),('provider_ref',)])
        for query in ('UPDATE nexus_family_reply_refs SET provider_ref=provider_ref','DELETE FROM nexus_family_reply_refs','TRUNCATE nexus_family_reply_refs'):
            with self.subTest(query=query),self.assertRaises(psycopg.errors.InsufficientPrivilege):
                with runtime() as c:c.execute(query)
        with owner() as c:c.execute("UPDATE nexus_family_pilot_events SET delivery_state='queued' WHERE clinic_id='foreign-clinic' AND event_digest=%s",('b'*64,))
        http=FakeHTTP(clinic='foreign-clinic',event='b'*64)
        with actual_sender_io(http):
            with self.assertRaises(PermissionError):send(event='b'*64,clinic='foreign-clinic')
        self.assertEqual(http.calls,0);self.assertEqual(state('b'*64,'foreign-clinic'),'queued')
    def test_04_revocation_preflight_and_concurrent_unknown_attempt_never_retries(self):
        apply_acl();http=FakeHTTP(uncertain=True)
        with owner() as c:c.execute('REVOKE INSERT(provider_ref) ON nexus_family_reply_refs FROM nexus_pilot_runtime_v1')
        with actual_sender_io(http):
            with self.assertRaises(PermissionError):send()
        self.assertEqual(http.calls,0);self.assertEqual(state(),'queued')
        with owner() as c:c.execute('GRANT INSERT(provider_ref) ON nexus_family_reply_refs TO nexus_pilot_runtime_v1')
        barrier=threading.Barrier(2);results=[];errors=[];pids=[]
        def attempt():
            barrier.wait()
            try:results.append(send())
            except PermissionError:results.append('denied')
            except Exception as e:errors.append(type(e).__name__)
        with actual_sender_io(http,pids):
            threads=[threading.Thread(target=attempt) for _ in range(2)]
            for t in threads:t.start()
            for t in threads:t.join(10);self.assertFalse(t.is_alive())
            self.assertEqual(errors,[]);self.assertEqual(results.count('denied'),1)
            result=next(r for r in results if isinstance(r,dict));self.assertFalse(result['meta_accepted']);self.assertFalse(result['retry_allowed'])
            self.assertEqual(http.calls,1);self.assertGreaterEqual(len(set(pids)),2);self.assertEqual(state(),'unknown')
            with self.assertRaises(PermissionError):send()
        self.assertEqual(http.calls,1);self.assertEqual(state(),'unknown')
        with runtime() as c:self.assertEqual(c.execute('SELECT count(*) FROM nexus_family_reply_refs').fetchone(),(0,))

if __name__=='__main__':
    acknowledge()
    with conn() as c:print('Disposable identity:',validate(c),flush=True)
    suite=unittest.defaultTestLoader.loadTestsFromTestCase(WhatsAppReplyACLPG)
    if suite.countTestCases()!=4:raise SystemExit('Expected exactly four WhatsApp ACL cases')
    result=unittest.TextTestRunner(verbosity=2).run(suite)
    raise SystemExit(0 if result.wasSuccessful() else 1)
