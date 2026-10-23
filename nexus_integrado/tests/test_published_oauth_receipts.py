"""Published host and actual sender/receipt SQL with synthetic provider replies."""
import base64
from datetime import datetime, timedelta, timezone
from io import BytesIO
import hashlib
import hmac
import json
import os
import re
import sqlite3
import tempfile
import unittest
from unittest.mock import Mock, patch

from nexus_adaptacao import family_pilot_pg as pilot
from nexus_adaptacao import family_pilot_receipts as ledger
from nexus_adaptacao import family_pilot_send_once as sender
from nexus_adaptacao import google_integration_runtime as google
from nexus_adaptacao.meta_webhook_wsgi import application

CLINIC='fixture'
PHONE='1368227223044885'
PATIENT='0000000000001'
KEY='fixture-digest-key-12345678901234567890'
EVENT='a'*64
PROVIDER='wamid.RUNTIME_FIXTURE'
ENV={
 'NEXUS_META_PROBE_ENABLED':'1',
 'NEXUS_META_APP_SECRET':'fixture-signature-key-12345678901234567890',
 'NEXUS_META_CLINIC_PHONE_IDS_JSON':json.dumps({CLINIC:PHONE}),
 'NEXUS_META_FAMILY_PILOT_ENABLED':'1',
 'NEXUS_META_FAMILY_PILOT_SEND_ENABLED':'1',
 'NEXUS_META_FAMILY_SEND_APPROVED':'1',
 'NEXUS_FAMILY_SEND_ALLOWED_ROLE':'PAI',
 'NEXUS_META_TEST_PHONE_NUMBER_ID':PHONE,
 'NEXUS_META_EVENT_DIGEST_KEY':KEY,
 'NEXUS_META_ACCESS_TOKEN':'synthetic-access-token-'+'x'*40,
 'NEXUS_META_GRAPH_VERSION':'v24.0',
 'NEXUS_META_POSTGRES_DSN':'postgresql://fixture.invalid/never_connect',
}


class Cursor:
 def __init__(self, db): self.cur=db.cursor();self.catalog_rows=None
 def __enter__(self): return self
 def __exit__(self,*args): self.cur.close()
 def execute(self,sql,args=()):
  self.catalog_rows=None
  # PostgreSQL metadata is an explicit fixture; SQLite is NOT PG catalog proof.
  # Actual ledger relations are still touched by preceding SELECT LIMIT 0.
  if 'FROM pg_catalog.pg_class c' in sql or 'FROM pg_catalog.pg_constraint k' in sql:
   from test_family_receipts_schema_gate import catalog
   self.catalog_rows=catalog()[0 if 'FROM pg_catalog.pg_class c' in sql else 1]
   return
  sql=sql.replace('%s','?').replace(' FOR UPDATE OF e','').replace(' FOR UPDATE','')
  sql=sql.replace('DEFAULT CLOCK_TIMESTAMP()','DEFAULT CURRENT_TIMESTAMP').replace('DEFAULT NOW()','DEFAULT CURRENT_TIMESTAMP')
  sql=sql.replace(",\n    CONSTRAINT five_minutes_only CHECK (closes_at=opens_at + INTERVAL '5 minutes')",'')
  return self.cur.execute(sql,args)
 def fetchone(self): return self.cur.fetchone()
 def fetchall(self): return self.catalog_rows if self.catalog_rows is not None else self.cur.fetchall()
 @property
 def rowcount(self): return self.cur.rowcount


class Connection:
 def __init__(self, owner):
  self.owner=owner
  self.db=sqlite3.connect(owner.path)
  self.db.execute('PRAGMA foreign_keys=ON')
 def __enter__(self): return self
 def cursor(self): return Cursor(self.db)
 def __exit__(self,kind,value,tb):
  try:
   if kind: self.db.rollback()
   elif self.owner.fail_commit:
    self.db.rollback()
    raise RuntimeError('synthetic commit failure')
   else: self.db.commit()
  finally: self.db.close()


class ReceiptRuntimeTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
  self.path=self.tmp.name+'/fixture.db';self.fail_commit=False
  self.digest=pilot._digest(KEY.encode(),'family_contact',CLINIC,PATIENT)
  with Connection(self) as conn:
   cur=conn.cursor()
   cur.execute('CREATE TABLE nexus_family_pilot_contacts (clinic_id TEXT,contact_digest TEXT,role TEXT,consent_confirmed BOOLEAN)')
   cur.execute('INSERT INTO nexus_family_pilot_contacts VALUES (%s,%s,%s,TRUE)',(CLINIC,self.digest,'PAI'))
   ledger.install_pilot_runtime_schema(cur,confirmation='INSTALL_FICTIONAL_PILOT_RUNTIME_SCHEMA')
   cur.execute('INSERT INTO nexus_family_pilot_events (clinic_id,event_digest,sender_digest,reply_text,delivery_state) VALUES (%s,%s,%s,%s,%s)',(CLINIC,EVENT,self.digest,'SIMULACAO fixture','queued'))
  self.connect=patch('psycopg.connect',side_effect=lambda *a,**k:Connection(self)).start()
  self.addCleanup(patch.stopall)
  self.response=Mock();self.response.status=200
  self.response.read.return_value=json.dumps({'messages':[{'id':PROVIDER}]}).encode()
  context=Mock();context.__enter__=Mock(return_value=self.response);context.__exit__=Mock(return_value=False)
  self.opener=Mock();self.opener.open.return_value=context
  patch.object(sender.urllib.request,'build_opener',return_value=self.opener).start()
 def send(self):
  return sender.send_prepared_reply_once(ENV,clinic_id=CLINIC,sender=PATIENT,event_digest=EVENT)
 def raw(self,state='delivered'):
  return json.dumps({'object':'whatsapp_business_account','entry':[{'changes':[{'field':'messages','value':{
   'messaging_product':'whatsapp','metadata':{'phone_number_id':PHONE},
   'statuses':[{'id':PROVIDER,'recipient_id':PATIENT,'status':state}]}}]}]}).encode()
 def receive(self,state='delivered',valid=True):
  raw=self.raw(state);captured={}
  sig=hmac.new(ENV['NEXUS_META_APP_SECRET'].encode(),raw,hashlib.sha256).hexdigest()
  request={'REQUEST_METHOD':'POST','PATH_INFO':'/webhooks/whatsapp','QUERY_STRING':'',
   'CONTENT_TYPE':'application/json','CONTENT_LENGTH':str(len(raw)),'wsgi.input':BytesIO(raw),
   'HTTP_X_HUB_SIGNATURE_256':'sha256='+(sig if valid else '0'*64)}
  with patch.dict(os.environ,ENV,clear=True):
   body=b''.join(application(request,lambda status,headers:captured.update(status=status)))
  return captured['status'],body
 def inspect(self):
  with Connection(self) as conn:
   return ledger.inspect_reply_receipts(conn.cursor(),clinic_id=CLINIC,event_digest=EVENT)
 def test_send_then_signed_delivery_is_linked_and_duplicate_safe(self):
  result=self.send();self.assertTrue(result['receipt_link_persisted']);self.assertFalse(result['delivery_confirmed'])
  self.assertEqual(self.receive()[0],'200 OK');self.assertEqual(self.receive()[0],'200 OK')
  self.assertTrue(self.inspect()['delivery_confirmed'])
  with self.assertRaises(PermissionError):self.send()
  self.assertEqual(self.opener.open.call_count,1)
 def test_receipt_before_response_is_reconciled(self):
  self.assertEqual(self.receive()[0],'200 OK');self.assertFalse(self.inspect()['delivery_confirmed'])
  self.assertTrue(self.send()['delivery_confirmed'])
 def test_failed_receipt_cannot_erase_delivery(self):
  self.send();self.receive();self.receive('failed')
  result=self.inspect();self.assertTrue(result['delivery_confirmed']);self.assertTrue(result['failure_observed'])
 def test_invalid_signature_never_touches_database(self):
  self.connect.reset_mock();self.assertEqual(self.receive(valid=False)[0],'403 Forbidden')
  self.connect.assert_not_called()
 def test_inbound_failed_commit_returns_503_without_receipt(self):
  self.send();self.fail_commit=True
  self.assertEqual(self.receive()[0],'503 Service Unavailable');self.fail_commit=False
  self.assertFalse(self.inspect()['delivery_confirmed'])
 def test_accepted_send_with_lost_commit_has_no_false_binding_or_retry(self):
  def response(*a):
   self.fail_commit=True
   return json.dumps({'messages':[{'id':PROVIDER}]}).encode()
  self.response.read.side_effect=response
  result=self.send();self.fail_commit=False
  self.assertTrue(result['meta_accepted']);self.assertFalse(result['receipt_link_persisted'])
  self.assertFalse(self.inspect()['correlated'])
  with self.assertRaises(PermissionError):self.send()
  self.assertEqual(self.opener.open.call_count,1)
 def test_malformed_or_duplicate_provider_identity_stays_unknown(self):
  self.response.read.return_value=b'{"messages":[{"id":"wamid.a","id":"wamid.b"}]}'
  self.assertFalse(self.send()['meta_accepted']);self.assertFalse(self.inspect()['correlated'])
 def test_opted_out_contact_can_retain_receipt_without_send(self):
  self.send()
  with Connection(self) as conn:conn.cursor().execute('UPDATE nexus_family_pilot_contacts SET consent_confirmed=FALSE')
  self.assertEqual(self.receive()[0],'200 OK');self.assertTrue(self.inspect()['delivery_confirmed'])
  self.assertEqual(self.opener.open.call_count,1)
 def test_schema_failure_prevents_provider_attempt(self):
  with patch.object(ledger,'verify_schema',side_effect=RuntimeError('fixture')):
   with self.assertRaises(RuntimeError):self.send()
  self.opener.open.assert_not_called()
 def test_report_counts_only_correlated_outgoing_responses(self):
  from nexus_adaptacao.family_pilot_report import prepare_family_report
  self.receive();self.send()
  with Connection(self) as conn:
   report=prepare_family_report(conn.cursor(),CLINIC)
  self.assertEqual(report['technical']['responses_with_delivery_receipt'],1)
  self.assertEqual(report['technical']['responses_with_provider_reference'],1)


class GoogleRuntimeTests(unittest.TestCase):
 def call(self,app,path='/oauth/google/status',**changes):
  captured={};env={'PATH_INFO':path,'REQUEST_METHOD':'GET','wsgi.url_scheme':'https','HTTP_HOST':'fixture.example.invalid',**changes}
  body=b''.join(app(env,lambda status,headers:captured.update(status=status,headers=dict(headers))))
  return captured,json.loads(body)
 def config(self):
  return {'NEXUS_GOOGLE_OAUTH_ENABLED':'1','NEXUS_GOOGLE_CLIENT_ID':'fixture.apps.googleusercontent.com',
   'NEXUS_GOOGLE_CLIENT_SECRET':'fixture-secret','NEXUS_GOOGLE_ORIGIN':'https://fixture.example.invalid',
   'NEXUS_GOOGLE_BINDINGS_JSON':json.dumps([['operator','clinic','fixture@example.invalid','subject']]),
   'NEXUS_GOOGLE_ENCRYPTION_KEY_B64':base64.b64encode(b'k'*32).decode(),
   'NEXUS_GOOGLE_INDEX_KEY_B64':base64.b64encode(b'i'*32).decode(),
   'NEXUS_META_POSTGRES_DSN':'postgresql://fixture.invalid/never_connect'}
 def test_published_routes_no_longer_404_and_never_fake_connection(self):
  with patch.dict(os.environ,{},clear=True):
   for path in google.ROUTES:
    method=google.ROUTES[path]
    captured,body=self.call(application,path,REQUEST_METHOD=method)
    self.assertEqual(captured['status'],'503 Service Unavailable')
    self.assertTrue(body['oauth_routes_published']);self.assertFalse(body['google_connected'])
 def test_missing_settings_never_fetch_certificates(self):
  fetch=Mock(side_effect=AssertionError('network'))
  self.call(google.GoogleIntegrationRuntime({},cert_fetch=fetch));fetch.assert_not_called()
 def test_configured_factory_assembles_encrypted_pg_sessions_without_io(self):
  connect=Mock(side_effect=AssertionError('database'));flow=Mock(side_effect=AssertionError('Google'))
  now=datetime.now(timezone.utc)
  oauth,login=google.build_runtime(self.config(),now=now,certificates={'test':'synthetic-certificate-'*4},
   certificates_valid_until=now+timedelta(minutes=5),connect=connect,flow_factory=flow)
  self.assertTrue(oauth.enabled);self.assertTrue(login.enabled)
  self.assertEqual(oauth.callback_path,'/oauth/google/callback')
  self.assertEqual(login.callback_path,'/operator/login/callback')
  connect.assert_not_called();flow.assert_not_called()
 def test_foreign_host_cannot_trigger_network(self):
  fetch=Mock(side_effect=AssertionError('network'))
  captured,_=self.call(google.GoogleIntegrationRuntime(self.config(),cert_fetch=fetch),HTTP_HOST='foreign.invalid')
  self.assertEqual(captured['status'],'400 Bad Request');fetch.assert_not_called()
 def test_secrets_and_callback_query_never_appear_in_errors(self):
  fetch=Mock(side_effect=RuntimeError('TOP-SECRET'))
  _,body=self.call(google.GoogleIntegrationRuntime(self.config(),cert_fetch=fetch),'/oauth/google/callback',QUERY_STRING='code=TOP-SECRET')
  self.assertNotIn('TOP-SECRET',json.dumps(body))
 def test_shared_key_rejected(self):
  env=self.config();env['NEXUS_GOOGLE_INDEX_KEY_B64']=env['NEXUS_GOOGLE_ENCRYPTION_KEY_B64']
  with self.assertRaises(ValueError):google.build_runtime(env,now=datetime.now(timezone.utc),certificates={},certificates_valid_until=datetime.now(timezone.utc))
