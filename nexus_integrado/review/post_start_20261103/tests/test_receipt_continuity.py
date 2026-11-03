import unittest,json,sqlite3,io,hmac,hashlib,time
from contextlib import closing
from threading import Event
from unittest.mock import patch
import test_family_supervised_host as fixture
from nexus_adaptacao.family_pilot_receipts import inspect_reply_receipts

class Tests(unittest.TestCase):
    def setUp(self):
        self.f=fixture.Tests('runTest');self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.begun=Event();self.release=Event();original=self.f.host._worker.run_once
        def paused(**kwargs):
            if getattr(self,'pause_after_create',False):
                result=original(**kwargs);self.begun.set();self.release.wait(3);return result
            self.begun.set();self.release.wait(3);return original(**kwargs)
        p=patch.object(self.f.host._worker,'run_once',side_effect=paused);p.start();self.addCleanup(p.stop)
        self.addCleanup(self.release.set)
        if getattr(self,'pause_before_authority',False):
            current=self.f.host._handoff._current
            def paused_current(entry,state):
                self.begun.set();self.release.wait(3);return current(entry,state)
            p=patch.object(self.f.host._handoff,'_current',side_effect=paused_current);p.start();self.addCleanup(p.stop)
        with closing(sqlite3.connect(self.f.f.f.path)) as db,db:
            db.executescript('''CREATE TABLE nexus_family_pilot_meta_statuses(clinic_id TEXT,event_digest TEXT,provider_state TEXT,PRIMARY KEY(clinic_id,event_digest));
            CREATE TABLE nexus_family_pilot_audit(clinic_id TEXT,event_digest TEXT,role TEXT,event_kind TEXT,outcome TEXT);''')
        guard=fixture.renewal.guard_sql
        def receipt_guard(cur,sql):
            if sql.lstrip().startswith('SELECT role,consent_confirmed FROM nexus_family_pilot_contacts'):return
            return guard(cur,sql)
        execute=fixture.renewal.Cursor.execute
        def translated(cur,sql,args=()):return execute(cur,sql.replace('::jsonb',''),args)
        for p in (patch.object(fixture.renewal,'guard_sql',side_effect=receipt_guard),patch.object(fixture.renewal.Cursor,'execute',translated),patch.object(fixture.renewal.Cursor,'fetchall',lambda cur:cur.cur.fetchall(),create=True)):
            p.start();self.addCleanup(p.stop)
        fixture.hooks.post_worker_init(self.f.worker)
        out,response=self.f.receive();self.assertEqual(out['status'],'200 OK');self.assertEqual(b''.join(response),b'ok');self.assertTrue(self.begun.wait(1))
    def receipt(self,status='delivered',phone=None,mixed=False):
        data=json.loads(self.f.raw);v=data['entry'][0]['changes'][0]['value']
        if not mixed:v.pop('messages',None)
        v['statuses']=[{'id':'wamid.synthetic.fixture','status':status,'recipient_id':fixture.PATIENT}]
        if phone:v['metadata']['phone_number_id']=phone
        return json.dumps(data,separators=(',',':')).encode()
    def receive(self,raw,valid=True):
        out={};signature='sha256='+hmac.new(fixture.ephemeral.SECRET,raw,hashlib.sha256).hexdigest()
        if not valid:signature='sha256='+'0'*64
        e={'PATH_INFO':'/webhooks/whatsapp','REQUEST_METHOD':'POST','QUERY_STRING':'','CONTENT_TYPE':'application/json','CONTENT_LENGTH':str(len(raw)),'wsgi.input':io.BytesIO(raw),'HTTP_X_HUB_SIGNATURE_256':signature}
        result=self.f.host(e,lambda status,headers:out.update(status=status));return out['status'],b''.join(result)
    def receipt_count(self):
        with closing(sqlite3.connect(self.f.f.f.path)) as db:return db.execute('SELECT COUNT(*) FROM nexus_family_reply_receipts').fetchone()[0]
    def finish(self):
        self.release.set();self.assertTrue(self.f.send.wait(2));self.assertTrue(self.f.host.stop(timeout=2))
    def test_signed_status_during_worker_persists_and_replay_deduplicates(self):
        raw=self.receipt();self.assertEqual(self.receive(raw)[0],'200 OK');self.assertEqual(self.receipt_count(),1)
        self.assertEqual(self.receive(raw)[0],'200 OK');self.assertEqual(self.receipt_count(),1)
        self.assertEqual(self.f.f.calls.count('POST'),0);self.assertEqual(self.f.send_count,[])
        self.finish();self.assertEqual(self.f.f.calls.count('POST'),1);self.assertEqual(self.f.send_count,[1])
        with self.f.f.connect() as conn:
            with conn.cursor() as cur:r=inspect_reply_receipts(cur,clinic_id='nexus-piloto',event_digest=self.f.f.f.source)
        self.assertTrue(r['delivery_confirmed']);self.assertFalse(r['retry_allowed'])
    def test_invalid_signature_never_bypasses_queue_or_persists(self):
        self.assertEqual(self.receive(self.receipt(),valid=False)[0],'403 Forbidden');self.assertEqual(self.receipt_count(),0)
    def test_wrong_route_never_persists(self):
        status,_=self.receive(self.receipt(phone='999999999999999'))
        self.assertNotEqual(status,'200 OK');self.assertEqual(self.receipt_count(),0)
    def test_mixed_payload_does_not_gain_receipt_bypass(self):
        status,_=self.receive(self.receipt(mixed=True));self.assertNotEqual(status,'200 OK');self.assertEqual(self.receipt_count(),0)
    def test_invalid_status_does_not_gain_receipt_bypass(self):
        status,_=self.receive(self.receipt(status='made_up'));self.assertNotEqual(status,'200 OK');self.assertEqual(self.receipt_count(),0)
    def test_messages_remain_blocked_while_worker_runs(self):
        self.assertEqual(self.receive(self.f.raw)[0],'503 Service Unavailable');self.assertEqual(self.receipt_count(),0)
    def test_storage_failure_does_not_ack_or_send(self):
        with patch('nexus_adaptacao.family_pilot_receipts.record_verified_receipt',side_effect=RuntimeError('synthetic storage failure')):
            self.assertEqual(self.receive(self.receipt())[0],'503 Service Unavailable')
        self.assertEqual(self.receipt_count(),0);self.assertEqual(self.f.send_count,[])
        self.assertEqual(self.f.f.calls.count('POST'),0)
    def test_non_dict_status_does_not_escape_handler_or_bypass(self):
        data=json.loads(self.receipt());data['entry'][0]['changes'][0]['value']['statuses']=[None]
        status,_=self.receive(json.dumps(data).encode())
        self.assertEqual(status,'503 Service Unavailable');self.assertEqual(self.receipt_count(),0)
    def test_non_dict_message_does_not_escape_handler_or_bypass(self):
        data=json.loads(self.f.raw);data['entry'][0]['changes'][0]['value']['messages']=[None]
        status,_=self.receive(json.dumps(data).encode())
        self.assertEqual(status,'503 Service Unavailable');self.assertEqual(self.receipt_count(),0)
