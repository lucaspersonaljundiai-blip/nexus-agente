"""Public WSGI with real journal, operator verifier, handoff and bounded queue.
DB uses translated synthetic SQLite; provider/sender transport are fake.
"""
import hmac,hashlib,io,json,os,sqlite3,unittest
from contextlib import closing
from datetime import datetime,timedelta
from unittest.mock import patch
import test_family_ephemeral_recipient as fixture
import test_family_supervised_renewal as renewal
from test_family_pilot_pg import PHONE
from test_family_pilot_offer_snapshot import KEY
from nexus_adaptacao.family_reserved_queue import ReservedQueue,QueueUnavailable
from nexus_adaptacao.meta_webhook_application import application

class Tests(unittest.TestCase):
    def setUp(self):
        self.f=fixture.Tests('runTest');self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.queue=ReservedQueue(capacity=1,enabled=True)
        self.cfg={'NEXUS_META_PROBE_ENABLED':'1','NEXUS_META_APP_SECRET':fixture.SECRET.decode(),
            'NEXUS_META_CLINIC_PHONE_IDS_JSON':json.dumps({'nexus-piloto':PHONE}),
            'NEXUS_META_FAMILY_PILOT_ENABLED':'1','NEXUS_META_EVENT_DIGEST_KEY':KEY.decode(),
            'NEXUS_META_TEST_PHONE_NUMBER_ID':PHONE,'NEXUS_META_POSTGRES_DSN':'postgresql://fixture'}
    def receive(self,raw=None,consume=True,schema_failure=False):
        raw=raw or self.f.raw
        environ={'PATH_INFO':'/webhooks/whatsapp','REQUEST_METHOD':'POST','QUERY_STRING':'',
            'CONTENT_TYPE':'application/json','CONTENT_LENGTH':str(len(raw)),'wsgi.input':io.BytesIO(raw),
            'HTTP_X_HUB_SIGNATURE_256':'sha256='+hmac.new(fixture.SECRET,raw,hashlib.sha256).hexdigest()}
        out={}
        with patch.dict(os.environ,self.cfg,clear=True),\
             patch('nexus_adaptacao.google_service_scram_pg.connect_service',side_effect=lambda *a,**k:self.f.f.connect()),\
             patch('nexus_adaptacao.family_pilot_pg.require_runtime_schema',side_effect=RuntimeError('synthetic rollback') if schema_failure else None):
            response=application(environ,lambda status,headers:out.update(status=status),
                calendar_pilot=self.f.f.composition,recipient_handoff=self.f.handoff,pilot_queue=self.queue)
            if consume:out['body']=b''.join(response)
            else:out['response']=response
        return out
    def test_authenticated_staged_redelivery_is_reserved_and_published(self):
        result=self.receive(consume=False)
        self.assertEqual(result['status'],'200 OK')
        with self.assertRaises(QueueUnavailable):self.queue.take()
        self.assertEqual(b''.join(result['response']),b'ok')
        task=self.queue.take();self.assertTrue(callable(task));self.assertNotIn('POST',self.f.f.calls)
        one,two,three=self.f.fake_send()
        with patch.dict(os.environ,self.f.send_env,clear=True),one,two,three:
            sent=task()
        self.assertTrue(sent['meta_accepted']);self.assertEqual(self.f.f.calls.count('POST'),1)
        with self.assertRaises(PermissionError):task()
        self.assertEqual(self.f.f.calls.count('POST'),1)
    def test_queue_full_fails_before_ingest(self):
        token=self.queue.reserve()
        with patch.object(self.f.f.composition,'ingest',side_effect=AssertionError('ingest executed')):
            result=self.receive()
        self.assertEqual(result['status'],'503 Service Unavailable');self.queue.cancel(token)
    def test_foreign_replay_rejected(self):
        raw=self.f.make_raw('wamid.ephemeral.synthetic','NXS1.'+'a'*64,sender='5511000000002')
        result=self.receive(raw)
        self.assertIn(result['status'],('400 Bad Request','403 Forbidden','503 Service Unavailable'))
        self.assertNotIn('POST',self.f.f.calls)
        self.assertEqual(self.f.f.state()[0],('staged',))
    def test_ingest_error_releases_reservation(self):
        result=self.receive(schema_failure=True)
        self.assertEqual(result['status'],'503 Service Unavailable')
        token=self.queue.reserve();self.queue.cancel(token)
        self.assertEqual(self.f.f.state()[0],('staged',))
    def test_capture_failure_is_503_and_same_signed_replay_recovers(self):
        original=self.f.handoff._schedule
        self.f.handoff._schedule=lambda *args:(_ for _ in ()).throw(RuntimeError('synthetic failure'))
        self.assertEqual(self.receive()['status'],'503 Service Unavailable')
        self.assertIsNone(self.f.handoff._entry)
        self.f.handoff._schedule=original
        self.assertEqual(self.receive()['status'],'200 OK')
        self.assertTrue(callable(self.queue.take()));self.assertEqual(self.f.f.state()[0],('staged',))
    def test_publication_failure_returns_503_and_replay_recovers(self):
        with patch.object(self.queue,'publish',side_effect=RuntimeError('synthetic failure')):
            self.assertEqual(self.receive()['status'],'503 Service Unavailable')
        self.assertIsNone(self.f.handoff._entry)
        self.assertEqual(self.receive()['status'],'200 OK')
        self.assertTrue(callable(self.queue.take()));self.assertEqual(self.f.f.state()[0],('staged',))
    def test_closed_response_abandons_unreleased_task(self):
        result=self.receive(consume=False);gen=result['response']
        self.assertEqual(next(gen),b'ok');gen.close()
        self.assertIsNone(self.f.handoff._entry)
        with self.assertRaises(QueueUnavailable):self.queue.take()
    def test_unconsumed_response_close_abandons(self):
        result=self.receive(consume=False);result['response'].close()
        self.assertIsNone(self.f.handoff._entry)
        token=self.queue.reserve();self.queue.cancel(token)
    def test_shutdown_discards_ready_handoff_and_rejects_ingest(self):
        self.assertEqual(self.receive()['status'],'200 OK')
        self.queue.shutdown();self.assertIsNone(self.f.handoff._entry)
        self.assertEqual(self.receive()['status'],'503 Service Unavailable')
        self.assertNotIn('POST',self.f.f.calls)
    def test_unknown_journal_replay_never_schedules(self):
        with closing(sqlite3.connect(self.f.f.f.path)) as db,db:
            db.execute("UPDATE nexus_family_calendar_writes SET state='unknown'")
        self.assertEqual(self.receive()['status'],'503 Service Unavailable')
        with self.assertRaises(QueueUnavailable):self.queue.take()
        self.assertNotIn('POST',self.f.f.calls)

    def _new_confirmation(self,fail_publish=False):
        f=self.f.f
        with closing(sqlite3.connect(f.f.path)) as db,db:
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
                (f.f.now-timedelta(minutes=1)).isoformat(),(f.f.now+timedelta(minutes=2)).isoformat()))
        execute=renewal.Cursor.execute;fetch=renewal.Cursor.fetchone
        def translated(cur,sql,args=()):
            # Preserve the exact protected PostgreSQL authority contract before
            # translating only the SQLite booking/window statements.
            if sql==renewal._SQL:return execute(cur,sql,args)
            cur.window=sql.lstrip().startswith('SELECT opens_at,closes_at')
            if sql!='SELECT CLOCK_TIMESTAMP()':sql=sql.replace('CLOCK_TIMESTAMP()',"'"+f.f.now.isoformat()+"'")
            sql=sql.replace(' FOR SHARE','').replace('::timestamptz','').replace('::jsonb','')
            return execute(cur,sql,args)
        def fetched(cur):
            row=fetch(cur)
            if row is not None and getattr(cur,'window',False):return tuple(datetime.fromisoformat(x) for x in row)
            return row
        with patch.object(renewal.Cursor,'execute',translated),patch.object(renewal.Cursor,'fetchone',fetched),\
             patch('nexus_adaptacao.family_pilot_window.phase',return_value='open'):
            with patch.object(f.adapter,'prepare_in_transaction',side_effect=RuntimeError('synthetic rollback')):
                failed=self.receive()
            self.assertEqual(failed['status'],'503 Service Unavailable')
            with closing(sqlite3.connect(f.f.path)) as db:
                self.assertEqual(db.execute('SELECT COUNT(*) FROM nexus_family_pilot_bookings').fetchone(),(0,))
                self.assertEqual(db.execute('SELECT COUNT(*) FROM nexus_family_pilot_events').fetchone(),(0,))
            token=self.queue.reserve();self.queue.cancel(token)
            if fail_publish:
                with patch.object(self.queue,'publish',side_effect=RuntimeError('synthetic publication failure')):
                    failed=self.receive()
                self.assertEqual(failed['status'],'503 Service Unavailable')
                self.assertEqual(f.state()[0],('staged',));self.assertIsNone(self.f.handoff._entry)
            result=self.receive(consume=False)
            self.assertEqual(result['status'],'200 OK')
            self.assertEqual(f.state()[0],('staged',))
            with self.assertRaises(QueueUnavailable):self.queue.take()
            self.assertEqual(b''.join(result['response']),b'ok')
            task=self.queue.take();self.assertNotIn('POST',f.calls)
            one,two,three=self.f.fake_send()
            with patch.dict(os.environ,self.f.send_env,clear=True),one,two,three:
                sent=task()
            self.assertTrue(sent['meta_accepted']);self.assertEqual(f.calls.count('POST'),1)

    def test_new_confirmation_commits_before_queue_publication(self):
        self._new_confirmation()

    def test_new_commit_publication_failure_and_authenticated_replay(self):
        self._new_confirmation(fail_publish=True)
