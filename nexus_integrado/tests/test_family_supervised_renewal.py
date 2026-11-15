"""Synthetic integration: real READ verifier, provider, renewal and journal.

SQLite translates the SQL contract; encrypted authority rows, session resolver,
Google transport and occupancy owner are synthetic. Not a PostgreSQL, network,
patient-consent or concurrency test. No real recipients or messages.
"""
from contextlib import closing
from dataclasses import replace
from datetime import timedelta
import copy,hashlib,json,sqlite3,unittest
import hmac
from unittest.mock import patch
import test_family_current_read_authority_pg as authfixture
from nexus_adaptacao.family_calendar_read_composition import OperatorSnapshotReader,build_current_family_provider
from nexus_adaptacao.family_calendar_provider_pg import ProviderUnavailable
from nexus_adaptacao.family_current_read_authority_pg import CurrentOperatorReadAuthority,_SQL
from nexus_adaptacao.family_calendar_pilot_composition import FamilyCalendarPilotComposition
from nexus_adaptacao.family_calendar_write_pg import FamilyCalendarWritePG
from nexus_adaptacao.family_supervised_calendar_worker import SupervisedCalendarWorker
from nexus_adaptacao.calendar_write_candidate import CalendarWriteCandidate,TestCalendarGrant,HttpResponse,WRITE_SCOPE
from test_family_calendar_write_pg import guard_sql

class Cursor:
    def __init__(self,conn):self.conn=conn;self.cur=conn.db.cursor();self.special=None
    def __enter__(self):return self
    def __exit__(self,*args):self.close();return False
    def execute(self,sql,args=()):
        guard_sql(self,sql);self.special=None
        if "current_user='nexus_pilot_runtime_v1'" in sql and 'has_column_privilege' in sql:
            self.special=(True,);return  # synthetic catalog; real role/ACL tested against local PG
        if sql=='SHOW transaction_isolation':self.special=('read committed',);return
        if sql=='SELECT CLOCK_TIMESTAMP()':self.special=(self.conn.owner.f.now,);return
        owner=self.conn.owner;a=owner.a
        if sql==_SQL:
            if args!=a.expected:raise AssertionError('foreign authority indexes')
            row=a.row[:];row[23]=owner.f.now;self.special=tuple(row) if owner.authority_present else None;return
        if 'FROM nexus_calendar_policy_v1.policies WHERE binding_hash=' in sql:
            self.special=tuple(a.row[11:20])+(owner.f.now,);return
        if 'FROM nexus_oauth_v1.tokens t' in sql:
            self.special=tuple(a.row[20:23]) if owner.authority_present else None;return
        self.prompt=sql.lstrip().startswith('SELECT s.stage,s.selected_slot') and 'x.selection_event_digest,c.role' in ' '.join(sql.split())
        self.selection=sql.lstrip().startswith('SELECT s.stage,s.selected_slot') and not self.prompt
        self.selection_recipient=sql.lstrip().startswith('SELECT c.role,c.consent_confirmed,e.delivery_state')
        # The production handoff now uses immutable JSON binding provenance.
        # SQLite in this synthetic fixture needs its equivalent JSON operator.
        self.handoff=(sql.lstrip().startswith('SELECT j.contact_digest,j.source_event_digest,j.state')
            or sql.lstrip().startswith("SELECT j.contact_digest,(j.binding_json::jsonb->>'source_event_digest'),j.state"))
        self.recovery=sql.lstrip().startswith('SELECT j.binding_json,j.state,b.confirmation_offer_snapshot')
        translated=sql.replace("(j.binding_json::jsonb->>'source_event_digest')",
                               "json_extract(j.binding_json, '$.source_event_digest')")
        self.cur.execute(translated.replace(' FOR UPDATE OF b,e','').replace(' FOR UPDATE OF e','').replace(' FOR UPDATE','').replace('%s','?'),args)
    @property
    def rowcount(self):return self.cur.rowcount
    def fetchone(self):
        if self.special is not None:return self.special
        row=self.cur.fetchone()
        if row is not None and getattr(self,'selection',False):
            row=list(row);row[6]=bool(row[6]);return tuple(row)
        if row is not None and getattr(self,'prompt',False):
            row=list(row);row[7]=bool(row[7]);return tuple(row)
        if row is not None and getattr(self,'selection_recipient',False):
            row=list(row);row[1]=bool(row[1]);return tuple(row)
        if row is not None and getattr(self,'handoff',False):
            row=list(row);row[4]=bool(row[4]);return tuple(row)
        if row is not None and getattr(self,'recovery',False):
            row=list(row);row[7]=bool(row[7]);return tuple(row)
        return row
    def close(self):self.cur.close()
class Connection:
    def __init__(self,owner):
        self.owner=owner;self.db=sqlite3.connect(owner.f.path);self.autocommit=False;self.closed=False;owner.f.active+=1
    def cursor(self):return Cursor(self)
    def commit(self):self.db.commit()
    def rollback(self):self.db.rollback()
    def close(self):
        if not self.closed:self.db.close();self.closed=True;self.owner.f.active-=1
    def __enter__(self):return self
    def __exit__(self,kind,value,tb):
        try:self.rollback() if kind else self.commit()
        finally:self.close()
        return False

class Tests(unittest.TestCase):
    def setUp(self):
        self.a=authfixture.Tests('runTest');self.a.setUp();self.addCleanup(self.a.doCleanups)
        self.f=self.a.f;self.authority_present=True;self.calls=[];self.external=None;self.timeout=False;self.busy=False
        if hasattr(self,'fixture_contact'):self.f.contact=self.fixture_contact
        if hasattr(self,'fixture_source'):self.f.source=self.fixture_source
        # All real repositories share this synthetic connection factory/key custody.
        self.a.connect=self.connect;self.a.store._connect=self.connect;self.a.policy._connect=self.connect;self.a.vault._connect=self.connect
        clock=lambda:self.f.now
        self.a.resolver._clock=clock;self.a.reader._clock=clock;self.a.policy._clock=clock;self.a.vault._clock=clock
        def page(url,headers):
            self.assertEqual(self.f.active,0,'Google network inside DB transaction')
            self.calls.append('READ')
            if self.busy:
                t=self.f.start
                return {'items':[{'id':'fixture-busy','start':{'dateTime':t.isoformat()},'end':{'dateTime':(t+timedelta(minutes=30)).isoformat()}}]}
            return {'items':[]}
        self.a.reader._page=page
        self.authority=CurrentOperatorReadAuthority(reader=self.a.reader,environ=self.a.env,binding=self.a.binding,
            connect=self.connect,cipher=self.a.cipher,index_key=self.a.key,clock=clock,enabled=True)
        self.snapshot=OperatorSnapshotReader(reader=self.a.reader,environ=self.a.env,binding=self.a.binding,enabled=True)
        self.provider=build_current_family_provider(connect=self.connect,load_configuration=lambda cur,c:self.f.config,
            authenticate_configuration=lambda cur,c:self.f.authorized,current_read_authority=self.authority,
            occupancy_authority=self.f.authority,snapshot_reader=self.snapshot,binding=self.a.binding,enabled=True)
        self.f.provider=self.provider;self.f.connect=self.connect
        self.f.refresh=lambda:self.provider.refresh('nexus-piloto',None,self.f.start-timedelta(days=1),self.f.start+timedelta(days=1))
        offer,binding,_=self.f.prepare_selection()
        # The older fixture omits ttl_seconds; use a valid synthetic offer with
        # exact original selection, never a production row or authorization.
        offer['ttl_seconds']=101
        self.offer=offer;self.offer_id=offer['id'];self.binding=binding
        with closing(sqlite3.connect(self.f.path)) as db,db:
            db.executescript('''ALTER TABLE nexus_family_pilot_sessions ADD COLUMN stage TEXT;
                ALTER TABLE nexus_family_pilot_sessions ADD COLUMN selected_slot TEXT;
                CREATE TABLE nexus_family_pilot_contacts(clinic_id TEXT,contact_digest TEXT,role TEXT,consent_confirmed BOOLEAN);
                CREATE TABLE nexus_family_pilot_bookings(clinic_id TEXT,slot_id TEXT,contact_digest TEXT,confirmation_event_digest TEXT,confirmation_offer_snapshot TEXT,PRIMARY KEY(clinic_id,slot_id));
                CREATE TABLE nexus_family_pilot_events(clinic_id TEXT,event_digest TEXT,sender_digest TEXT,reply_text TEXT,reply_payload TEXT,delivery_state TEXT,PRIMARY KEY(clinic_id,event_digest));
                CREATE TABLE nexus_family_calendar_writes(clinic_id TEXT,operation_id TEXT,booking_id TEXT,slot_id TEXT,contact_digest TEXT,source_event_digest TEXT,binding_json TEXT,fingerprint TEXT,state TEXT,revision INTEGER,attempted_at TEXT,updated_at TEXT,event_id TEXT,etag TEXT,PRIMARY KEY(clinic_id,operation_id));''')
            db.execute('UPDATE nexus_family_pilot_sessions SET stage=?,selected_slot=?,offer_snapshot=? WHERE clinic_id=? AND contact_digest=?',
                ('confirm','slot',json.dumps(offer),'nexus-piloto',self.f.contact))
            db.execute('INSERT INTO nexus_family_pilot_contacts VALUES(?,?,?,?)',('nexus-piloto',self.f.contact,'PAI',True))
        intent=binding.intent
        self.grant=TestCalendarGrant(intent.clinic_id,intent.calendar_id,intent.professional_id,intent.unit_id,
            self.f.now+timedelta(hours=1),'fixture-token-not-a-real-token-1234',(WRITE_SCOPE,),True)
        def transport(request):
            self.assertEqual(self.f.active,0,'provider transport inside transaction')
            self.calls.append(request.method)
            if request.method=='GET':return HttpResponse(200,copy.deepcopy(self.external)) if self.external and not self.timeout else HttpResponse(404)
            self.external=copy.deepcopy(request.body);self.external['etag']='"fixture"'
            if self.timeout:raise TimeoutError('synthetic unknown')
            return HttpResponse(201,copy.deepcopy(self.external))
        self.adapter=FamilyCalendarWritePG(self.connect,self.provider.write_authority,
            lambda binding,prewrite:CalendarWriteCandidate(self.grant,transport=transport,clock=clock,prewrite_check=prewrite),enabled=True)
        self.composition=FamilyCalendarPilotComposition(calendar_provider=self.provider,calendar_adapter=self.adapter,enabled=True)
        self.worker=SupervisedCalendarWorker(composition=self.composition,authority=self.authority,enabled=True)
    def connect(self):return Connection(self)
    def renew(self):return self.worker.refresh_after_selection(clinic_id='nexus-piloto',contact_digest=self.f.contact,offer_id=self.offer_id)
    def stage(self):
        # A synthetic already-verified confirmation event and its persisted offer.
        offer=json.dumps(self.offer,sort_keys=True,separators=(',',':'),ensure_ascii=True)
        b=replace(self.binding,offer_sha256=hashlib.sha256(offer.encode()).hexdigest())
        with self.provider('nexus-piloto',self.f.contact) as scope,self.connect() as conn,closing(conn.cursor()) as cur:
            scope.begin(cur);self.assertTrue(scope.revalidate_selection(cur,b,self.offer))
            cur.execute('INSERT INTO nexus_family_pilot_bookings VALUES(%s,%s,%s,%s,%s)',('nexus-piloto','slot',self.f.contact,self.f.source,offer))
            cur.execute('INSERT INTO nexus_family_pilot_events VALUES(%s,%s,%s,%s,%s,%s)',('nexus-piloto',self.f.source,self.f.contact,'',None,'none'))
            result=self.adapter.prepare_in_transaction(cur,b,scope.check)
            self.assertFalse(result.persisted)
        return b
    def state(self):
        with closing(sqlite3.connect(self.f.path)) as db:
            return db.execute('SELECT state FROM nexus_family_calendar_writes').fetchone(),db.execute('SELECT delivery_state,reply_text FROM nexus_family_pilot_events').fetchone()
    def test_refresh_then_real_journal_applies_once_and_holds_reply_until_applied(self):
        self.f.now+=timedelta(seconds=1);evidence=self.renew();self.assertEqual(len(evidence),64)
        b=self.stage();self.assertEqual(self.state()[1],('none',''))
        outcome=self.worker.run_once(clinic_id='nexus-piloto',operation_id=b.intent.operation_id)
        self.assertEqual((outcome.state,outcome.confirmation_queued),('applied',True))
        self.assertEqual(self.state()[1][0],'queued');self.assertEqual(self.calls.count('POST'),1)
        self.assertEqual(self.worker.run_once(clinic_id='nexus-piloto',operation_id=b.intent.operation_id).state,'applied')
        self.assertEqual(self.calls.count('POST'),1)
    def test_conflict_after_selection_blocks_stage_and_keeps_reply_uncreated(self):
        self.f.now+=timedelta(seconds=1);self.busy=True;self.renew()
        with self.assertRaises(ProviderUnavailable):self.stage()
        self.assertNotIn('POST',self.calls);self.assertIsNone(self.state()[1])
    def test_session_expired_or_foreign_contact_cannot_renew(self):
        self.f.now+=timedelta(seconds=1);before=len(self.calls)
        with self.assertRaises(PermissionError):self.worker.refresh_after_selection(clinic_id='nexus-piloto',contact_digest='f'*64,offer_id=self.offer_id)
        with self.assertRaises(PermissionError):self.worker.refresh_after_selection(clinic_id='nexus-piloto',contact_digest=self.f.contact,offer_id='F'*32)
        self.assertEqual(len(self.calls),before)
        self.f.now+=timedelta(hours=2)
        with self.assertRaises(PermissionError):self.renew()
        self.assertNotIn('POST',self.calls)
    def test_revoked_contact_or_session_stops_before_google_read(self):
        self.f.now+=timedelta(seconds=1);before=len(self.calls)
        with closing(sqlite3.connect(self.f.path)) as db,db:
            db.execute('UPDATE nexus_family_pilot_contacts SET consent_confirmed=0')
        with self.assertRaises(PermissionError):self.renew()
        self.assertEqual(len(self.calls),before)
        with closing(sqlite3.connect(self.f.path)) as db,db:
            db.execute('UPDATE nexus_family_pilot_contacts SET consent_confirmed=1')
        self.a.row[2]=True
        with self.assertRaises(PermissionError):self.renew()
        self.assertEqual(len(self.calls),before)
    def test_changed_selection_during_read_never_acknowledges_refresh(self):
        self.f.now+=timedelta(seconds=1)
        def change_selection(url,headers):
            self.assertEqual(self.f.active,0)
            with closing(sqlite3.connect(self.f.path)) as db,db:
                db.execute("UPDATE nexus_family_pilot_sessions SET stage='idle'")
            return {'items':[]}
        self.a.reader._page=change_selection
        with self.assertRaisesRegex(PermissionError,'reconcile privately'):self.renew()
        with closing(sqlite3.connect(self.f.path)) as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM nexus_family_calendar_evidence').fetchone()[0],2)
        self.assertNotIn('POST',self.calls)
    def test_timeout_reconciles_without_second_post_and_retains_reply(self):
        self.f.now+=timedelta(seconds=1);self.renew();b=self.stage();self.timeout=True
        result=self.worker.run_once(clinic_id='nexus-piloto',operation_id=b.intent.operation_id)
        self.assertEqual(result.state,'unknown');self.assertEqual(self.state()[1],('none',''))
        self.worker.run_once(clinic_id='nexus-piloto',operation_id=b.intent.operation_id)
        self.assertEqual(self.calls.count('POST'),1);self.assertEqual(self.state()[1],('none',''))
    def test_foreign_recipient_cannot_reach_send_transport(self):
        from nexus_adaptacao.family_pilot_send_once import send_prepared_reply_once
        key='fixture-only-key-not-real-0123456789'
        registered='5511000000001';foreign='5511000000002';calls=[]
        expected=hmac.new(key.encode(),('family_contact\0nexus-piloto\0'+registered).encode(),hashlib.sha256).hexdigest()
        class SendCursor:
            def __enter__(self):return self
            def __exit__(self,*args):pass
            def execute(self,sql,args=()):
                calls.append((sql,args))
                self.catalog="current_user='nexus_pilot_runtime_v1'" in sql and 'has_column_privilege' in sql
                if 'JOIN nexus_family_pilot_contacts' in sql:
                    self.assert_foreign=args[2]!=expected
            def fetchone(self):return (True,) if self.catalog else None
        class SendConnection:
            def __init__(self):self.cur=SendCursor()
            def __enter__(self):return self
            def __exit__(self,*args):pass
            def cursor(self):return self.cur
        env={'NEXUS_META_FAMILY_PILOT_ENABLED':'1','NEXUS_META_FAMILY_PILOT_SEND_ENABLED':'1',
             'NEXUS_META_FAMILY_SEND_APPROVED':'1','NEXUS_FAMILY_SEND_ALLOWED_ROLE':'PAI',
             'NEXUS_META_TEST_PHONE_NUMBER_ID':'1368227223044885','NEXUS_META_EVENT_DIGEST_KEY':key,
             'NEXUS_META_ACCESS_TOKEN':'fixture-token-not-real-'+'x'*32,
             'NEXUS_META_GRAPH_VERSION':'v24.0','NEXUS_META_POSTGRES_DSN':'postgresql://fixture'}
        conn=SendConnection()
        with patch('nexus_adaptacao.google_service_scram_pg.connect_service',return_value=conn), \
             patch('urllib.request.build_opener',side_effect=AssertionError('Network forbidden')):
            with self.assertRaises(PermissionError):
                send_prepared_reply_once(env,clinic_id='nexus-piloto',sender=foreign,event_digest='a'*64)
        self.assertTrue(conn.cur.assert_foreign)
        self.assertFalse(any(sql.lstrip().startswith('UPDATE ') for sql,_ in calls))

if __name__=='__main__':unittest.main()
