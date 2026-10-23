"""Real PG composition: change outbox -> unchanged sender -> signed receipts.

Calendar/Meta, booking-to-contact binding and consent are synthetic fixtures.
No ingress patient identity, live OAuth, real transport or deployment is proved.
"""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from io import BytesIO
import hashlib
import hmac
import json
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import psycopg

from scripts import morpheus_booking_changes_pg_suite as changes
from morpheus_booking_changes import ChangeStore
from morpheus_change_confirmation import BINDING_SCHEMA_SQL, dispatch_change_confirmation
from nexus_adaptacao import family_pilot_pg as pilot
from nexus_adaptacao import family_pilot_receipts as ledger
from nexus_adaptacao.family_pilot_send_once import send_prepared_reply_once
from nexus_adaptacao.meta_webhook_wsgi import application

CASE_COUNT = 17
RECIPIENT = '5511000000001'
PHONE = '1368227223044885'
KEY = b'fictional-change-confirmation-key-123456789'
SECRET = b'fictional-change-confirmation-secret-12345'


class Cursor:
    def __init__(self, connection):
        self.connection = connection
        self.cur = connection.db.cursor()
    def __enter__(self): return self
    def __exit__(self, *args): self.cur.close()
    def execute(self, sql, args=()):
        self.connection.observe(sql)
        self.cur.execute(sql,args)
        return self
    def fetchone(self): return self.cur.fetchone()
    def fetchall(self): return self.cur.fetchall()
    @property
    def rowcount(self): return self.cur.rowcount


class Connection:
    def __init__(self, owner):
        self.owner, self.phase = owner, None
        self.db = changes.connect()
        self.db.execute('SET search_path TO morpheus_confirmation_v1')
    def observe(self, sql):
        if 'INSERT INTO nexus_family_pilot_events' in sql: self.phase='queue'
        if "SET delivery_state='attempted'" in sql: self.phase='send_claim'
        if 'INSERT INTO nexus_family_reply_refs' in sql: self.phase='send_result'
        if 'INSERT INTO nexus_family_reply_receipts' in sql: self.phase='receipt'
    def execute(self, sql, args=()):
        self.observe(sql)
        return self.db.execute(sql,args)
    def cursor(self): return Cursor(self)
    def __enter__(self): return self
    def commit(self):
        if self.owner.commit_fault == (self.phase,'before'):
            raise OSError('Synthetic commit failure')
        self.db.commit()
        if self.owner.commit_fault == (self.phase,'after'):
            raise OSError('Synthetic commit acknowledgement loss')
    def close(self): self.db.close()
    def __exit__(self, kind, value, tb):
        try:
            if kind is None: self.commit()
            else: self.db.rollback()
        finally: self.close()


class ConfirmationPGTests(changes.ChangePGTests):
    def setUp(self):
        super().setUp()
        self.commit_fault=None
        self.meta_attempts=0
        self.http_hook=None
        self.active_event=None
        self.recipient=RECIPIENT
        self.contact=hmac.new(KEY,('family_contact\0clinic-a\0'+RECIPIENT).encode(),hashlib.sha256).hexdigest()
        with changes.connect(True) as db:
            db.execute('CREATE SCHEMA morpheus_confirmation_v1')
        self.addCleanup(self.drop_confirmation_schema)
        with changes.connect(True) as db:
            db.execute('SET LOCAL search_path TO morpheus_confirmation_v1')
            # Unchanged pilot sender/webhook run CREATE IF NOT EXISTS on each
            # call. Limit that test-only permission to this disposable schema.
            # The booking journal still has no application CREATE permission.
            db.execute('GRANT USAGE,CREATE ON SCHEMA morpheus_confirmation_v1 TO nexus_oauth_test_app')
            db.execute(pilot._EVENTS_SQL)
            db.execute('''CREATE TABLE nexus_family_pilot_contacts (
                clinic_id TEXT, contact_digest TEXT, consent_confirmed BOOLEAN, role TEXT,
                PRIMARY KEY(clinic_id,contact_digest))''')
            db.execute(BINDING_SCHEMA_SQL)
            ledger.install_schema(db.cursor())
            db.execute('''INSERT INTO nexus_family_pilot_contacts VALUES ('clinic-a',%s,TRUE,'PAI')''',(self.contact,))
            db.execute('''INSERT INTO morpheus_changes_v1.confirmation_contacts VALUES ('clinic-a','booking-a',%s)''',(self.contact,))
            for table in ('nexus_family_pilot_events','nexus_family_pilot_contacts',
                          'nexus_family_reply_refs','nexus_family_reply_receipts'):
                db.execute('GRANT SELECT,INSERT,UPDATE ON '+table+' TO nexus_oauth_test_app')
            db.execute('GRANT SELECT ON morpheus_changes_v1.confirmation_contacts TO nexus_oauth_test_app')
        self.confirm_store=ChangeStore(self.connect,'clinic-a',mode='synthetic-only')
        for p in (patch.dict('sys.modules',{'psycopg':SimpleNamespace(connect=self.connect)}),
                  patch('urllib.request.build_opener',return_value=SimpleNamespace(open=self.open_request))):
            p.start();self.addCleanup(p.stop)

    def drop_confirmation_schema(self):
        with changes.connect(True) as db:
            db.execute('DROP SCHEMA morpheus_confirmation_v1 CASCADE')

    def connect(self,*args,**kwargs):
        if args and args != ('postgresql://fixture.invalid/unused',):
            raise AssertionError('Unexpected DSN')
        return Connection(self)

    def env(self):
        return {'NEXUS_META_PROBE_ENABLED':'1','NEXUS_META_APP_SECRET':SECRET.decode(),
            'NEXUS_META_CLINIC_PHONE_IDS_JSON':json.dumps({'clinic-a':PHONE}),
            'NEXUS_META_FAMILY_PILOT_ENABLED':'1','NEXUS_META_FAMILY_PILOT_SEND_ENABLED':'1',
            'NEXUS_META_FAMILY_SEND_APPROVED':'1','NEXUS_FAMILY_SEND_ALLOWED_ROLE':'PAI',
            'NEXUS_META_TEST_PHONE_NUMBER_ID':PHONE,'NEXUS_META_EVENT_DIGEST_KEY':KEY.decode(),
            'NEXUS_META_ACCESS_TOKEN':'fictional-token-never-real-'+'x'*32,
            'NEXUS_META_GRAPH_VERSION':'v24.0','NEXUS_META_POSTGRES_DSN':'postgresql://fixture.invalid/unused'}

    def dispatch(self,intent=None,**kwargs):
        return dispatch_change_confirmation(intent or self.move,self.confirm_store,self.env(),
            self.recipient,send_once=kwargs.get('send_once',self.sender),mode='synthetic-only')

    def sender(self,env,**kwargs):
        self.active_event=kwargs['event_digest']
        return send_prepared_reply_once(env,**kwargs)

    def open_request(self,request,timeout):
        self.assertEqual(json.loads(request.data)['to'],RECIPIENT)
        self.assertEqual(self.delivery_state(), 'attempted')
        with changes.connect() as db:
            self.assertFalse(db.execute('SELECT pg_try_advisory_xact_lock(hashtextextended(%s,0))',
                (self.store.scope_lock_key(self.move),)).fetchone()[0])
        self.meta_attempts+=1
        if self.http_hook: self.http_hook()
        raw=json.dumps({'messages':[{'id':self.provider_id()}]}).encode()
        class Response:
            status=200
            def __enter__(self): return self
            def __exit__(self,*args): pass
            def read(self,count): return raw
        return Response()

    def provider_id(self): return 'wamid.CHANGE_FIXTURE_'+self.active_event[:16]

    def delivery_state(self,event=None):
        with self.connect() as db:
            row=db.execute('SELECT delivery_state FROM nexus_family_pilot_events WHERE event_digest=%s',
                (event or self.active_event,)).fetchone()
            return row[0] if row else None

    def snapshot(self):
        with self.connect() as db:
            return ledger.inspect_reply_receipts(db.cursor(),clinic_id='clinic-a',event_digest=self.active_event)

    def receipt(self,*,valid=True,expected_status=None):
        raw=json.dumps({'object':'whatsapp_business_account','entry':[{'changes':[{
            'field':'messages','value':{'messaging_product':'whatsapp',
            'metadata':{'phone_number_id':PHONE},'statuses':[{'id':self.provider_id(),
            'recipient_id':RECIPIENT,'status':'delivered'}]}}]}]}).encode()
        sig='sha256='+hmac.new(SECRET,raw,hashlib.sha256).hexdigest() if valid else 'sha256='+'0'*64
        env={'REQUEST_METHOD':'POST','PATH_INFO':'/webhooks/whatsapp','QUERY_STRING':'',
            'CONTENT_TYPE':'application/json','CONTENT_LENGTH':str(len(raw)),
            'wsgi.input':BytesIO(raw),'HTTP_X_HUB_SIGNATURE_256':sig}
        response={}
        with patch.dict('os.environ',self.env()):
            b''.join(application(env,lambda status,headers:response.update(status=status)))
        self.assertEqual(response['status'],expected_status or ('200 OK' if valid else '403 Forbidden'))
        return self.snapshot()

    def cancellation(self):
        return replace(self.move,operation='cancel',operation_id='cancel-new',expected_etag=self.booking()[2])

    def test_confirmation_01_reschedule_one_send_and_verified_receipt(self):
        self.assertTrue(self.outcome().may_notify)
        result=self.dispatch()
        self.assertTrue(result['meta_accepted']);self.assertTrue(result['receipt_link_persisted'])
        self.assertFalse(result['delivery_confirmed'])
        self.assertTrue(self.receipt()['delivery_confirmed'])
        self.assertIsNone(self.dispatch());self.assertEqual(self.meta_attempts,1)

    def test_confirmation_02_reschedule_then_cancel_have_separate_receipts(self):
        self.outcome();self.dispatch();first=self.active_event
        self.assertTrue(self.receipt()['delivery_confirmed'])
        cancel=self.cancellation();self.assertTrue(self.outcome(cancel).may_notify)
        self.assertTrue(self.dispatch(cancel)['meta_accepted'])
        second=self.active_event;self.assertNotEqual(first,second)
        self.assertTrue(self.receipt()['delivery_confirmed'])
        self.active_event=first;self.assertTrue(self.snapshot()['delivery_confirmed'])
        self.assertEqual(self.meta_attempts,2)

    def test_confirmation_03_staged_old_reply_blocked_after_cancellation(self):
        self.outcome();old=self.current_event().event_key
        self.commit_fault=('queue','after')
        with self.assertRaises(OSError):self.dispatch()
        self.commit_fault=None;self.assertEqual(self.delivery_state(old),'queued')
        cancel=self.cancellation();self.outcome(cancel)
        self.assertIsNone(self.dispatch());self.assertEqual(self.meta_attempts,0)
        self.assertTrue(self.dispatch(cancel)['meta_accepted']);self.assertEqual(self.meta_attempts,1)

    def test_confirmation_04_unknown_change_cannot_queue_or_send(self):
        self.cal.provider.fail_after='DELETE';self.outcome(self.cancel)
        self.assertIsNone(self.dispatch(self.cancel));self.assertEqual(self.meta_attempts,0)
        with self.connect() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM nexus_family_pilot_events').fetchone()[0],0)

    def test_confirmation_05_binding_consent_and_role_are_required(self):
        self.outcome();self.recipient='5511000000002'
        self.assertIsNone(self.dispatch());self.recipient=RECIPIENT
        for assignment in ('consent_confirmed=FALSE',"role='OTHER'"):
            with self.connect() as db:db.execute('UPDATE nexus_family_pilot_contacts SET '+assignment)
            self.assertIsNone(self.dispatch())
            with self.connect() as db:db.execute("UPDATE nexus_family_pilot_contacts SET consent_confirmed=TRUE,role='PAI'")
        def revoke_before_sender(env,**kwargs):
            with self.connect() as db:
                db.execute('UPDATE nexus_family_pilot_contacts SET consent_confirmed=FALSE')
            return self.sender(env,**kwargs)
        with self.assertRaises(PermissionError):self.dispatch(send_once=revoke_before_sender)
        with self.connect() as db:db.execute('UPDATE nexus_family_pilot_contacts SET consent_confirmed=TRUE')
        with changes.connect(True) as db:db.execute('DELETE FROM morpheus_changes_v1.confirmation_contacts')
        self.assertIsNone(self.dispatch());self.assertEqual(self.meta_attempts,0)

    def test_confirmation_06_lost_queue_ack_reuses_one_queued_reply(self):
        self.outcome();event=self.current_event().event_key
        self.commit_fault=('queue','after')
        with self.assertRaises(OSError):self.dispatch()
        self.assertEqual(self.meta_attempts,0);self.commit_fault=None
        self.assertEqual(self.delivery_state(event),'queued')
        self.assertTrue(self.dispatch()['meta_accepted'])
        self.assertIsNone(self.dispatch());self.assertEqual(self.meta_attempts,1)

    def test_confirmation_07_send_claim_rollback_prevents_http(self):
        self.outcome();self.commit_fault=('send_claim','before')
        with self.assertRaises(OSError):self.dispatch()
        self.commit_fault=None
        self.assertEqual(self.delivery_state(),'queued');self.assertEqual(self.meta_attempts,0)
        self.assertTrue(self.dispatch()['meta_accepted']);self.assertEqual(self.meta_attempts,1)

    def test_confirmation_08_send_claim_ack_loss_blocks_replay(self):
        self.outcome();self.commit_fault=('send_claim','after')
        with self.assertRaises(OSError):self.dispatch()
        self.commit_fault=None
        self.assertEqual(self.delivery_state(),'attempted');self.assertEqual(self.meta_attempts,0)
        self.assertIsNone(self.dispatch());self.assertEqual(self.meta_attempts,0)

    def test_confirmation_09_lost_provider_response_never_resends(self):
        self.outcome()
        def lost():raise TimeoutError('Synthetic lost response')
        self.http_hook=lost;result=self.dispatch()
        self.assertFalse(result['meta_accepted']);self.assertEqual(self.delivery_state(),'unknown')
        self.assertFalse(self.receipt()['delivery_confirmed'])
        self.assertIsNone(self.dispatch());self.assertEqual(self.meta_attempts,1)

    def test_confirmation_10_receipt_before_response_correlates_after_binding(self):
        self.outcome();self.active_event=self.current_event().event_key
        self.assertFalse(self.receipt()['delivery_confirmed'])
        self.assertTrue(self.dispatch()['delivery_confirmed']);self.assertEqual(self.meta_attempts,1)

    def test_confirmation_11_invalid_and_duplicate_receipts(self):
        self.outcome();self.dispatch()
        self.assertFalse(self.receipt(valid=False)['delivery_confirmed'])
        self.assertTrue(self.receipt()['delivery_confirmed'])
        self.assertTrue(self.receipt()['delivery_confirmed'])
        with self.connect() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM nexus_family_reply_receipts').fetchone()[0],1)
        self.assertEqual(self.meta_attempts,1)

    def test_confirmation_12_four_dispatchers_only_one_provider_attempt(self):
        self.outcome();barrier=threading.Barrier(4)
        def run(_):
            barrier.wait(timeout=10)
            return self.dispatch()
        with ThreadPoolExecutor(max_workers=4) as pool:results=list(pool.map(run,range(4)))
        self.assertEqual(sum(r is not None and r['meta_accepted'] for r in results),1)
        self.assertEqual(self.meta_attempts,1)

    def test_confirmation_13_new_change_waits_until_send_attempt_completes(self):
        self.outcome();cancel=self.cancellation();started=threading.Event()
        with ThreadPoolExecutor(max_workers=1) as pool:
            future=[]
            def claim():
                started.set()
                return ChangeStore(changes.connect,'clinic-a',mode='synthetic-only').claim(cancel)
            def during_http():
                future.append(pool.submit(claim))
                self.assertTrue(started.wait(timeout=2));self.assertFalse(future[0].done())
            self.http_hook=during_http
            self.assertTrue(self.dispatch()['meta_accepted'])
            self.assertTrue(future[0].result(timeout=5))
        self.assertIsNone(self.current_event());self.assertEqual(self.meta_attempts,1)

    def test_confirmation_14_callback_failure_releases_scope_lock(self):
        self.outcome()
        def broken(*args,**kwargs):raise OSError('Synthetic failure before sender')
        with self.assertRaises(OSError):self.dispatch(send_once=broken)
        self.assertTrue(self.store.claim(self.cancellation()))
        self.assertEqual(self.meta_attempts,0)

    def test_confirmation_15_binding_commit_failure_no_false_delivery_or_retry(self):
        self.outcome();self.commit_fault=('send_result','before')
        result=self.dispatch();self.commit_fault=None
        self.assertTrue(result['meta_accepted']);self.assertFalse(result['receipt_link_persisted'])
        self.assertFalse(result['delivery_confirmed']);self.assertFalse(self.receipt()['delivery_confirmed'])
        self.assertEqual(self.delivery_state(),'attempted')
        self.assertIsNone(self.dispatch());self.assertEqual(self.meta_attempts,1)

    def test_confirmation_16_conflicting_projection_is_not_overwritten(self):
        self.outcome();event=self.current_event().event_key
        with self.connect() as db:
            db.execute('''INSERT INTO nexus_family_pilot_events
                (clinic_id,event_digest,sender_digest,reply_text,delivery_state)
                VALUES ('clinic-a',%s,%s,'different text','queued')''',(event,self.contact))
        self.assertIsNone(self.dispatch());self.assertEqual(self.meta_attempts,0)

    def test_confirmation_17_existing_sender_requires_schema_create_fails_closed_without_it(self):
        self.outcome();self.active_event=self.current_event().event_key
        with changes.connect(True) as db:
            db.execute('REVOKE CREATE ON SCHEMA morpheus_confirmation_v1 FROM nexus_oauth_test_app')
        with self.assertRaises(psycopg.errors.InsufficientPrivilege):self.dispatch()
        self.assertEqual(self.meta_attempts,0);self.assertEqual(self.delivery_state(),'queued')
        self.assertFalse(self.receipt(expected_status='503 Service Unavailable')['delivery_confirmed'])
        with self.connect() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM nexus_family_reply_receipts').fetchone()[0],0)


def confirmation_suite():
    loader=unittest.TestLoader()
    loader.testMethodPrefix='test_confirmation_'
    suite=loader.loadTestsFromTestCase(ConfirmationPGTests)
    assert suite.countTestCases()==CASE_COUNT
    return suite
