"""Three opt-in AT001 cases. Real PG catalog/ACL; synthetic HTTP only.

Never starts PostgreSQL. Requires an already authorized disposable Unix lab.
"""
import getpass
import hashlib
import hmac
from io import BytesIO
import json
import os
from pathlib import Path
import unittest
from unittest.mock import Mock, patch
from nexus_adaptacao import family_pilot_receipts as ledger
from nexus_adaptacao import family_pilot_pg as pilot
from nexus_adaptacao import family_pilot_send_once as sender
from nexus_adaptacao.family_contacts_pg import _SCHEMA

OPT='local-synthetic-receipts-only'
SCHEMA='nexus_at001_receipts_test'
APP='nexus_oauth_test_app'
DB='nexus_oauth_lab'
ENABLED=(os.environ.get('NEXUS_PG_REAL_TESTS')=='local-synthetic-only' and
         os.environ.get('NEXUS_PG_RECEIPTS_TESTS')==OPT)

def guard():
    if os.environ.get('NEXUS_PG_REAL_TESTS')!='local-synthetic-only' or os.environ.get('NEXUS_PG_RECEIPTS_TESTS')!=OPT:
        raise RuntimeError('Explicit AT001 disposable lab opt-ins required')
    if any(k.startswith('PG') for k in os.environ):
        raise RuntimeError('Ambient PostgreSQL settings forbidden')
    root=Path(os.environ['NEXUS_PG_TEST_ROOT']).resolve()
    if root.name!='pg-local-lab' or (root/'LOCAL_SYNTHETIC_ONLY').read_text().strip()!='nexus-oauth-local-lab-v1':
        raise RuntimeError('Dedicated marked local lab required')
    return root

class ObservedCursor:
    def __init__(self,cur,queries):self.cur=cur;self.queries=queries
    def __enter__(self):self.cur.__enter__();return self
    def __exit__(self,*args):return self.cur.__exit__(*args)
    def __getattr__(self,name):return getattr(self.cur,name)
    def execute(self,sql,params=()):
        self.queries.append(sql)
        if not sql.lstrip().startswith(('SELECT ','INSERT ','UPDATE ')):
            raise AssertionError('Runtime attempted non-DML SQL')
        return self.cur.execute(sql,params)
class ObservedConnection:
    def __init__(self,db,queries):self.db=db;self.queries=queries
    def __enter__(self):self.db.__enter__();return self
    def __exit__(self,*args):return self.db.__exit__(*args)
    def cursor(self):return ObservedCursor(self.db.cursor(),self.queries)

@unittest.skipUnless(ENABLED,'AT001 PostgreSQL NOT executed without explicit disposable lab')
class RealReceiptSchemaTests(unittest.TestCase):
    def connect(self,admin=False):
        root=guard()
        return self.driver(host=str(root/'socket'),port=55439,dbname=DB,
            user=getpass.getuser() if admin else APP,connect_timeout=5,
            options='-c statement_timeout=5000 -c lock_timeout=2000 -c search_path='+SCHEMA+',pg_catalog',
            autocommit=False)
    def setUp(self):
        guard()
        import psycopg
        self.driver=psycopg.connect
        self.queries=[]
        with self.connect(True) as db:
            if db.execute('SHOW listen_addresses').fetchone()[0]!='':raise RuntimeError('Unix-only lab required')
            if db.execute('SELECT current_database()').fetchone()[0]!=DB:raise RuntimeError('Wrong lab database')
            if not 160000<=int(db.execute('SHOW server_version_num').fetchone()[0])<170000:raise RuntimeError('PG16 required')
            flags=db.execute('SELECT rolsuper,rolcreatedb,rolcreaterole,rolreplication,rolbypassrls FROM pg_roles WHERE rolname=%s',(APP,)).fetchone()
            if flags!=(False,False,False,False,False):raise RuntimeError('Restricted fixture role required')
            if db.execute('SELECT 1 FROM pg_namespace WHERE nspname=%s',(SCHEMA,)).fetchone():raise RuntimeError('Refuse pre-existing fixture schema')
            db.execute('CREATE SCHEMA '+SCHEMA)
            db.execute('REVOKE ALL ON SCHEMA '+SCHEMA+' FROM PUBLIC')
            db.execute(_SCHEMA)
            ledger.install_pilot_runtime_schema(db.cursor(),confirmation='INSTALL_FICTIONAL_PILOT_RUNTIME_SCHEMA')
            db.execute('GRANT USAGE ON SCHEMA '+SCHEMA+' TO '+APP)
            db.execute('GRANT SELECT,INSERT,UPDATE ON ALL TABLES IN SCHEMA '+SCHEMA+' TO '+APP)
        self.addCleanup(self.cleanup)
        self.env={'NEXUS_META_PROBE_ENABLED':'1','NEXUS_META_APP_SECRET':'fixture-signature-key-'+'k'*32,
            'NEXUS_META_CLINIC_PHONE_IDS_JSON':json.dumps({'fixture':'1368227223044885'}),
            'NEXUS_META_FAMILY_PILOT_ENABLED':'1','NEXUS_META_FAMILY_PILOT_SEND_ENABLED':'1',
            'NEXUS_META_FAMILY_SEND_APPROVED':'1','NEXUS_FAMILY_SEND_ALLOWED_ROLE':'PAI',
            'NEXUS_META_TEST_PHONE_NUMBER_ID':'1368227223044885','NEXUS_META_EVENT_DIGEST_KEY':'k'*32,
            'NEXUS_META_ACCESS_TOKEN':'t'*32,'NEXUS_META_GRAPH_VERSION':'v22.0',
            'NEXUS_META_POSTGRES_DSN':'postgresql://fixture.invalid/never-connected'}
        self.env.update({k:os.environ[k] for k in ('NEXUS_PG_REAL_TESTS','NEXUS_PG_RECEIPTS_TESTS','NEXUS_PG_TEST_ROOT')})
        digest=pilot._digest(b'k'*32,'family_contact','fixture','0000000000001')
        with self.connect(True) as db:
            db.execute("INSERT INTO nexus_family_pilot_contacts(clinic_id,role,contact_digest,consent_confirmed) VALUES('fixture','PAI',%s,TRUE)",(digest,))
            db.execute("INSERT INTO nexus_family_pilot_events(clinic_id,event_digest,sender_digest,reply_text) VALUES('fixture',%s,%s,'SIMULACAO fixture')",('a'*64,digest))
        with self.connect() as db:
            self.assertEqual((False,False),db.execute('SELECT has_schema_privilege(current_user,%s,\'CREATE\'),current_user=pg_get_userbyid(nspowner) FROM pg_namespace WHERE nspname=%s',(SCHEMA,SCHEMA)).fetchone())
            with self.assertRaises(psycopg.errors.InsufficientPrivilege):db.execute('CREATE TABLE forbidden(x integer)')
            db.rollback()
        def runtime_connect(*args,**kwargs):
            return ObservedConnection(self.connect(),self.queries)
        self.network=Mock()
        response=Mock();response.status=200;response.read.return_value=b'{"messages":[{"id":"wamid.AT001_FIXTURE"}]}'
        context=Mock();context.__enter__=Mock(return_value=response);context.__exit__=Mock(return_value=False)
        self.network.open.return_value=context
        self.connect_patch=patch('psycopg.connect',side_effect=runtime_connect)
        self.connect_patch.start();self.addCleanup(self.connect_patch.stop)
        self.http_patch=patch.object(sender.urllib.request,'build_opener',return_value=self.network)
        self.http_patch.start();self.addCleanup(self.http_patch.stop)
    def cleanup(self):
        with self.connect(True) as db:db.execute('DROP SCHEMA '+SCHEMA+' CASCADE')
    def send(self):return sender.send_prepared_reply_once(self.env,clinic_id='fixture',sender='0000000000001',event_digest='a'*64)
    def receive(self):
        raw=json.dumps({'object':'whatsapp_business_account','entry':[{'changes':[{'field':'messages','value':{
            'messaging_product':'whatsapp','metadata':{'phone_number_id':'1368227223044885'},
            'statuses':[{'id':'wamid.AT001_FIXTURE','recipient_id':'0000000000001','status':'delivered'}]}}]}]}).encode()
        signature=hmac.new(self.env['NEXUS_META_APP_SECRET'].encode(),raw,hashlib.sha256).hexdigest()
        request={'REQUEST_METHOD':'POST','PATH_INFO':'/webhooks/whatsapp','QUERY_STRING':'',
            'CONTENT_TYPE':'application/json','CONTENT_LENGTH':str(len(raw)),'wsgi.input':BytesIO(raw),
            'HTTP_X_HUB_SIGNATURE_256':'sha256='+signature}
        captured=[]
        with patch.dict(os.environ,self.env,clear=True):
            from nexus_adaptacao.meta_webhook_wsgi import application
            b''.join(application(request,lambda status,headers:captured.append(status)))
        return captured[0]
    def test_01_preinstalled_without_create_sends_fixture_and_signed_receipt(self):
        result=self.send();self.assertTrue(result['receipt_link_persisted'])
        self.assertEqual('200 OK',self.receive())
        with self.connect() as db:
            self.assertTrue(ledger.inspect_reply_receipts(db.cursor(),clinic_id='fixture',event_digest='a'*64)['delivery_confirmed'])
        self.assertEqual(1,self.network.open.call_count)
        self.assertTrue(any('FROM pg_catalog.pg_constraint' in q for q in self.queries))
        self.assertTrue(all(q.lstrip().startswith(('SELECT ','INSERT ','UPDATE ')) for q in self.queries))
    def reject(self):
        with self.assertRaises(ledger.ReceiptSchemaUnavailable):self.send()
        self.assertEqual('503 Service Unavailable',self.receive())
        self.network.open.assert_not_called()
        self.assertTrue(self.queries)
        self.assertTrue(all(q.lstrip().startswith('SELECT ') for q in self.queries))
        with self.connect(True) as db:
            self.assertEqual('queued',db.execute('SELECT delivery_state FROM nexus_family_pilot_events').fetchone()[0])
    def test_02_missing_ledger_fails_before_http_without_repair(self):
        with self.connect(True) as db:db.execute('DROP TABLE nexus_family_reply_receipts')
        self.reject()
        with self.connect(True) as db:self.assertIsNone(db.execute("SELECT to_regclass('nexus_family_reply_receipts')").fetchone()[0])
    def test_03_incompatible_ledger_fails_before_http_without_repair(self):
        # A PK column cannot drop NOT NULL in PostgreSQL. A narrower string
        # type is realizable while retaining the PK/CHECK, but violates TEXT.
        with self.connect(True) as db:
            db.execute('ALTER TABLE nexus_family_reply_receipts ALTER COLUMN provider_state TYPE VARCHAR(16)')
            self.assertEqual(('character varying(16)',True),db.execute(
                "SELECT format_type(atttypid,atttypmod),attnotnull FROM pg_attribute WHERE attrelid='nexus_family_reply_receipts'::regclass AND attname='provider_state'").fetchone())
        self.reject()
        self.assertTrue(any('FROM pg_catalog.pg_class' in q for q in self.queries))
        with self.connect(True) as db:
            self.assertEqual(('character varying(16)',True),db.execute(
                "SELECT format_type(atttypid,atttypmod),attnotnull FROM pg_attribute WHERE attrelid='nexus_family_reply_receipts'::regclass AND attname='provider_state'").fetchone())

if __name__=='__main__':unittest.main()
