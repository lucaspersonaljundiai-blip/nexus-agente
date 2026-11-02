"""Disposable PG16 SQL/column-ACL/RLS acceptance, never a Render test.

Requires NEXUS_ALLOW_DISPOSABLE_PG=fictitious-local-service-only and
NEXUS_RECEIPTS_TEST_DSN pointing to 127.0.0.1:55449/nexus_test, user agent.
Production host/TLS/SCRAM are NOT tested: connect_service is redirected to a
real fixture runtime connection, and ONLY dbname/TLS identity booleans are
adapted. SQL, role/session identity, privileges, row locks and commits are real.
No provider calls. Fixture schema comes from the selected product sources.
"""
import copy,hashlib,hmac,io,json,os,unittest
from contextlib import contextmanager
from datetime import datetime,timedelta,timezone
from unittest.mock import patch
import psycopg
from psycopg.conninfo import conninfo_to_dict,make_conninfo
from nexus_adaptacao import family_consent_only as m
from nexus_adaptacao import family_pilot_pg as pg
from nexus_adaptacao import family_pilot_receipts as receipts
from nexus_adaptacao import family_contacts_pg as contacts
from nexus_adaptacao import family_pilot_window as window

ROLE='nexus_pilot_runtime_v1'
TABLES=('nexus_family_reply_refs','nexus_family_reply_receipts','nexus_family_pilot_meta_statuses','nexus_family_pilot_audit','nexus_family_pilot_events','nexus_family_pilot_contacts')
KEY=b'D'*32
PASSWORD='fixture-runtime-only'
CONTACT=m._digest(KEY,'family_contact',m.CLINIC,'5500000000000')


def admin_dsn():
 if os.environ.get('NEXUS_ALLOW_DISPOSABLE_PG')!='fictitious-local-service-only':raise PermissionError('Disposable marker required')
 dsn=os.environ['NEXUS_RECEIPTS_TEST_DSN'];p=conninfo_to_dict(dsn)
 if (p.get('host')!='127.0.0.1' or p.get('port')!='55449' or p.get('dbname')!='nexus_test' or p.get('user')!='agent' or p.get('hostaddr') or p.get('service')):raise PermissionError('Only fixed disposable CI database')
 return dsn


def owner():return psycopg.connect(admin_dsn())
def runtime():return psycopg.connect(make_conninfo(admin_dsn(),user=ROLE,password=PASSWORD))


class GuardCursor:
 def __init__(self,c):self.c=c;self.identity=False
 def __enter__(self):self.c.__enter__();return self
 def __exit__(self,*args):return self.c.__exit__(*args)
 def execute(self,query,args=None):
  self.identity=query.lstrip().startswith("SELECT current_user='nexus_pilot_runtime_v1'")
  return self.c.execute(query,args)
 def fetchone(self):
  row=self.c.fetchone()
  if self.identity:
   assert len(row)==5 and row[0] is True and row[1] is True and row[4] is True,row
   self.identity=False
   # CI database is nexus_test and has no TLS; do not call these transport proofs.
   return (True,)*5
  return row
 def __getattr__(self,k):return getattr(self.c,k)


class GuardConnection:
 def __init__(self,c):self.c=c
 def __enter__(self):self.c.__enter__();return self
 def __exit__(self,*args):return self.c.__exit__(*args)
 def cursor(self):return GuardCursor(self.c.cursor())


def test_connection(_production_dsn,**options):
 assert options['sslmode']=='require' and options['connect_timeout']==5
 return GuardConnection(runtime())


def reset():
 with owner() as c:
  assert c.execute('SELECT current_database(),current_user').fetchone()==('nexus_test','agent')
  assert int(c.info.server_version)//10000==16
  if not c.execute('SELECT 1 FROM pg_roles WHERE rolname=%s',(ROLE,)).fetchone():
   c.execute("CREATE ROLE nexus_pilot_runtime_v1 LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS PASSWORD 'fixture-runtime-only'")
  for t in TABLES:c.execute('DROP TABLE IF EXISTS public.'+t+' CASCADE')
  for ddl in (pg._EVENTS_SQL,pg._META_STATUS_SQL,contacts._SCHEMA,window._AUDIT_DDL,*receipts._SCHEMA):c.execute(ddl)
  c.execute('GRANT USAGE ON SCHEMA public TO '+ROLE)
  for t in TABLES:c.execute('GRANT SELECT ON public.'+t+' TO '+ROLE)
  grants={
   'nexus_family_reply_receipts':'clinic_id,provider_ref,provider_state',
   'nexus_family_pilot_meta_statuses':'clinic_id,event_digest,provider_state',
   'nexus_family_pilot_events':'clinic_id,event_digest,sender_digest,reply_text,reply_payload,delivery_state',
   'nexus_family_pilot_audit':'clinic_id,event_digest,role,event_kind,outcome'}
  for table,cols in grants.items():c.execute(f'GRANT INSERT ({cols}) ON public.{table} TO {ROLE}')
  c.execute('GRANT UPDATE (consent_confirmed) ON public.nexus_family_pilot_contacts TO '+ROLE)
  c.execute('ALTER TABLE public.nexus_family_reply_refs ENABLE ROW LEVEL SECURITY')
  c.execute('CREATE POLICY fixture_runtime_read ON public.nexus_family_reply_refs FOR SELECT TO '+ROLE+' USING (true)')
  c.execute('INSERT INTO nexus_family_pilot_contacts(clinic_id,role,contact_digest,consent_confirmed) VALUES(%s,%s,%s,false)',(m.CLINIC,'MAE',CONTACT))


def environment():
 now=datetime.now(timezone.utc).replace(microsecond=0)
 return now,{m.ENABLE:'1',m.OPEN:(now-timedelta(minutes=5)).isoformat(),m.CLOSE:(now+timedelta(hours=1)).isoformat(),
  'NEXUS_META_TEST_PHONE_NUMBER_ID':m.PHONE,'NEXUS_META_CLINIC_PHONE_IDS_JSON':json.dumps({m.CLINIC:m.PHONE}),
  'NEXUS_META_EVENT_DIGEST_KEY':KEY.decode(),'NEXUS_META_APP_SECRET':'S'*32,
  'NEXUS_FAMILY_MULTI_ROLE_APPROVED':'1','NEXUS_FAMILY_SEND_ALLOWED_ROLES':'PAI,ESPOSA,MAE,IRMA',
  'NEXUS_META_POSTGRES_DSN':'postgresql://nexus_pilot_runtime_v1:fictional@dpg-dbcp0h7avr4c73ctspb0-a/nexus_whatsapp_test_inbox'}


def payload(now,state=None,text='ACEITO',identity='wamid.fixture-message',sender='5500000000000'):
 value={'messaging_product':'whatsapp','metadata':{'phone_number_id':m.PHONE}}
 if state:value['statuses']=[{'id':identity,'recipient_id':sender,'timestamp':str(int(now.timestamp())),'status':state}]
 else:value['messages']=[{'id':identity,'from':sender,'timestamp':str(int(now.timestamp())),'type':'text','text':{'body':text}}]
 return {'object':'whatsapp_business_account','entry':[{'id':m.WABA,'changes':[{'field':'messages','value':value}]}]}


def invoke(env,p):
 raw=json.dumps(p).encode();sig='sha256='+hmac.new(b'S'*32,raw,hashlib.sha256).hexdigest()
 request={'PATH_INFO':m.PATH,'REQUEST_METHOD':'POST','CONTENT_TYPE':'application/json','CONTENT_LENGTH':str(len(raw)),'wsgi.input':io.BytesIO(raw),'HTTP_X_HUB_SIGNATURE_256':sig}
 status=[]
 with patch('nexus_adaptacao.google_service_scram_pg.connect_service',side_effect=test_connection):
  body=b''.join(m.application(request,lambda s,h:status.append(s),env))
 return status[0],json.loads(body)


def rows(query,args=()):
 with owner() as c:return c.execute(query,args).fetchall()


class ConsentReceiptsPG(unittest.TestCase):
 def setUp(self):reset();self.now,self.env=environment()
 def send(self,state=None,**kw):return invoke(self.env,payload(self.now,state,**kw))[0]
 def assert_inert(self):
  self.assertEqual(rows("SELECT count(*) FROM nexus_family_pilot_events WHERE reply_text<>'' OR delivery_state<>'none'"),[(0,)])
  self.assertEqual(rows('SELECT consent_confirmed FROM nexus_family_pilot_contacts'),[(False,)])
 def test_01_exact_column_acl_and_rls(self):
  with runtime() as c:
   self.assertEqual(c.execute("SELECT rolsuper,rolbypassrls,rolcreaterole,rolcreatedb FROM pg_roles WHERE rolname=current_user").fetchone(),(False,)*4)
   for table,cols in [('nexus_family_reply_receipts',['clinic_id','provider_ref','provider_state']),('nexus_family_pilot_meta_statuses',['clinic_id','event_digest','provider_state'])]:
    self.assertFalse(c.execute('SELECT has_table_privilege(current_user,%s,\'INSERT\')',(table,)).fetchone()[0])
    for col in cols:self.assertTrue(c.execute('SELECT has_column_privilege(current_user,%s,%s,\'INSERT\')',(table,col)).fetchone()[0])
   self.assertEqual(c.execute("SELECT relrowsecurity,relforcerowsecurity FROM pg_class WHERE oid='public.nexus_family_reply_refs'::regclass").fetchone(),(True,False))
 def test_02_four_states_and_duplicate_are_inert(self):
  for state in ('sent','delivered','read','failed'):
   self.assertEqual(self.send(state,identity='wamid.fixture-receipt'),'200 OK')
   self.assertEqual(self.send(state,identity='wamid.fixture-receipt'),'200 OK')
  for table in ('nexus_family_reply_receipts','nexus_family_pilot_meta_statuses','nexus_family_pilot_audit','nexus_family_pilot_events'):
   self.assertEqual(rows('SELECT count(*) FROM '+table),[(4,)])
  self.assert_inert()
 def seed_binding(self,identity):
  ref=receipts._identity(clinic_id=m.CLINIC,phone_id=m.PHONE,sender_digest=CONTACT,provider_id=identity,digest_key=KEY)
  with owner() as c:
   c.execute("INSERT INTO nexus_family_pilot_events(clinic_id,event_digest,sender_digest,reply_text,reply_payload,delivery_state) VALUES(%s,%s,%s,'','null','accepted')",(m.CLINIC,'a'*64,CONTACT))
   c.execute('INSERT INTO nexus_family_reply_refs(clinic_id,provider_ref,event_digest) VALUES(%s,%s,%s)',(m.CLINIC,ref,'a'*64))
  return ref
 def inspect(self,ref):
  with runtime() as c:return receipts._snapshot(c.cursor(),m.CLINIC,ref)
 def test_03_receipt_before_binding_and_failed_never_erases_read(self):
  identity='wamid.fixture-early'
  self.assertEqual(self.send('read',identity=identity),'200 OK')
  ref=receipts._identity(clinic_id=m.CLINIC,phone_id=m.PHONE,sender_digest=CONTACT,provider_id=identity,digest_key=KEY)
  before=self.inspect(ref);self.assertFalse(before['correlated']);self.assertFalse(before['delivery_confirmed']);self.assertFalse(before['retry_allowed'])
  self.seed_binding(identity)
  self.assertEqual(self.send('failed',identity=identity),'200 OK')
  result=self.inspect(ref);self.assertTrue(result['delivery_confirmed']);self.assertTrue(result['failure_observed']);self.assertEqual(result['observed_states'],['read','failed']);self.assertFalse(result['retry_allowed'])
 def test_04_binding_before_receipt(self):
  identity='wamid.fixture-bound';ref=self.seed_binding(identity)
  self.assertEqual(self.send('delivered',identity=identity),'200 OK')
  result=self.inspect(ref);self.assertTrue(result['correlated']);self.assertTrue(result['delivery_confirmed']);self.assertFalse(result['retry_allowed'])
 def test_05_revoked_meta_insert_rolls_back_receipt(self):
  with owner() as c:c.execute('REVOKE INSERT (clinic_id,event_digest,provider_state) ON nexus_family_pilot_meta_statuses FROM '+ROLE)
  self.assertEqual(self.send('delivered',identity='wamid.fixture-revoked'),'503 Service Unavailable')
  for table in TABLES[:-1]:self.assertEqual(rows('SELECT count(*) FROM '+table),[(0,)])
  self.assert_inert()
 def test_06_unknown_sender_never_persists(self):
  self.assertEqual(self.send('delivered',sender='5511111111111'),'503 Service Unavailable')
  for table in TABLES[:-1]:self.assertEqual(rows('SELECT count(*) FROM '+table),[(0,)])
 def test_07_consent_stop_and_status_regression(self):
  self.assertEqual(self.send(identity='wamid.fixture-accept'),'200 OK')
  self.assertEqual(rows('SELECT consent_confirmed FROM nexus_family_pilot_contacts'),[(True,)])
  self.assertEqual(self.send(text='PARAR',identity='wamid.fixture-stop'),'200 OK')
  self.assertEqual(self.send('read',identity='wamid.fixture-after-stop'),'200 OK')
  self.assert_inert()
 def test_08_event_insert_denial_rolls_back_all_status_side_effects(self):
  with owner() as c:c.execute('REVOKE INSERT (clinic_id,event_digest,sender_digest,reply_text,reply_payload,delivery_state) ON nexus_family_pilot_events FROM '+ROLE)
  self.assertEqual(self.send('sent',identity='wamid.fixture-event-denied'),'503 Service Unavailable')
  for table in TABLES[:-1]:self.assertEqual(rows('SELECT count(*) FROM '+table),[(0,)])
  self.assert_inert()

if __name__=='__main__':unittest.main(verbosity=2)
