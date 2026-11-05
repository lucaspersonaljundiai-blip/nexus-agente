"""Read-only duplicate ACK proof; real SQLite, synthetic authority/provider I/O."""
import hashlib
import hmac
import io
import json
import os
import sqlite3
import unittest
from datetime import datetime,timedelta
from unittest.mock import patch

import test_family_professional_notice_handoff as fixture
from nexus_adaptacao import operator_whatsapp_send as operator


class CompletedConfirmationTests(unittest.TestCase):
    def setUp(self):
        self.f=fixture.HandoffNoticeTests('runTest');self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.h=self.f.f.handoff
        self.path=self.f.f.f.f.path
        self.env=self.f.env
        old_execute=fixture.handoff_fixture.renewal.Cursor.execute
        old_fetch=fixture.handoff_fixture.renewal.Cursor.fetchone
        def execute(cur,sql,args=()):
            cur.completed=sql.lstrip().startswith('SELECT j.binding_json,j.state,j.event_id,j.etag,')
            return old_execute(cur,sql,args)
        def fetch(cur):
            row=old_fetch(cur)
            if row is not None and getattr(cur,'completed',False):
                row=list(row);row[9]=bool(row[9]);row=tuple(row)
            return row
        for name,value in [('execute',execute),('fetchone',fetch)]:
            p=patch.object(fixture.handoff_fixture.renewal.Cursor,name,value)
            p.start();self.addCleanup(p.stop)
        self.f.f.capture()
        with patch.object(operator,'_post_once',return_value=('accepted','wamid.completed-professional',None)):
            result=self.f.dispatch()
        self.assertTrue(result['meta_accepted'])
        self.assertTrue(result['professional_notice']['provider_accepted'])
        self.args=dict(raw=self.f.f.raw,clinic_id='nexus-piloto',
            digest_key=fixture.handoff_fixture.KEY,phone_id=fixture.handoff_fixture.PHONE,
            signature=self.f.f.signature,app_secret=fixture.handoff_fixture.SECRET,
            routes={'nexus-piloto':fixture.handoff_fixture.PHONE},send_env=self.env)

    def completed(self,**changes):return self.h.completed_confirmation(**(self.args|changes))

    def test_exact_applied_with_two_accepted_outputs_ack_without_effect(self):
        calls=list(self.f.f.f.calls)
        with patch.object(operator,'_post_once') as send, \
                patch.object(self.f.f.f.worker,'run_once') as worker:
            self.assertTrue(self.completed());self.assertTrue(self.completed())
        send.assert_not_called();worker.assert_not_called()
        self.assertEqual(calls,self.f.f.f.calls)
        self.assertIsNone(self.h._entry)

    def test_unknown_journal_or_unrecorded_patient_output_never_ack(self):
        for state,delivery in [('staged','accepted'),('unknown','accepted'),
                               ('applied','attempted'),('applied','unknown')]:
            with sqlite3.connect(self.path) as db:
                db.execute('UPDATE nexus_family_calendar_writes SET state=?',(state,))
                db.execute('UPDATE nexus_family_pilot_events SET delivery_state=?',(delivery,))
            self.assertFalse(self.completed())

    def test_invalid_signature_and_changed_signed_button_are_not_same_confirmation(self):
        self.assertFalse(self.completed(signature='sha256='+'0'*64))
        body=json.loads(self.f.f.raw)
        body['entry'][0]['changes'][0]['value']['messages'][0]['interactive']['button_reply']['id']='NXS1.'+'f'*64
        raw=json.dumps(body).encode()
        signature='sha256='+hmac.new(self.args['app_secret'],raw,hashlib.sha256).hexdigest()
        self.assertFalse(self.completed(raw=raw,signature=signature))

    def test_foreign_sender_or_source_cannot_reuse_applied_result(self):
        for field,value in [('from','5511900000008'),('id','wamid.foreign-confirmation')]:
            body=json.loads(self.f.f.raw)
            body['entry'][0]['changes'][0]['value']['messages'][0][field]=value
            raw=json.dumps(body).encode()
            signature='sha256='+hmac.new(self.args['app_secret'],raw,hashlib.sha256).hexdigest()
            self.assertFalse(self.completed(raw=raw,signature=signature))

    def test_missing_patient_correlation_never_ack(self):
        with sqlite3.connect(self.path) as db:db.execute('DELETE FROM nexus_family_reply_refs')
        self.assertFalse(self.completed())

    def test_professional_unknown_rejected_or_not_claimed_never_ack_or_send(self):
        for state in ['unknown','attempted','rejected']:
            with sqlite3.connect(self.path) as db:
                db.execute('UPDATE nexus_operator_whatsapp_attempts SET state=?',(state,))
            with patch.object(operator,'_post_once') as send:self.assertFalse(self.completed())
            send.assert_not_called()
        with sqlite3.connect(self.path) as db:db.execute('DELETE FROM nexus_operator_whatsapp_attempts')
        self.assertFalse(self.completed())

    def test_expired_offer_is_identity_proof_only_and_creates_nothing(self):
        self.f.f.f.f.now=datetime.fromisoformat(self.f.f.f.offer['expires'])+timedelta(seconds=1)
        self.assertLess(self.f.f.f.f.now,self.f.f.f.worker._authority._context.expires_at)
        with patch.object(self.f.f.f.worker,'run_once') as worker:
            self.assertTrue(self.completed())
        worker.assert_not_called()

    def test_revoked_contact_or_changed_professional_configuration_never_ack(self):
        self.env['NEXUS_OPERATOR_WHATSAPP_ALLOWED_TO']='5511900000007'
        self.assertFalse(self.completed())
        self.env['NEXUS_OPERATOR_WHATSAPP_ALLOWED_TO']='5511900000009'
        with sqlite3.connect(self.path) as db:
            db.execute('UPDATE nexus_family_pilot_contacts SET consent_confirmed=0')
        self.assertFalse(self.completed())

    def wsgi_replay(self):
        from nexus_adaptacao.meta_webhook_application import application
        from nexus_adaptacao.family_reserved_queue import ReservedQueue,QueueUnavailable
        composition=self.f.f.f.composition
        queue=ReservedQueue(capacity=2,enabled=True);self.addCleanup(queue.shutdown)
        env=dict(self.env,NEXUS_META_PROBE_ENABLED='1',
                 NEXUS_META_APP_SECRET=fixture.handoff_fixture.SECRET.decode())
        raw=self.f.f.raw;out={}
        request={'PATH_INFO':'/webhooks/whatsapp','REQUEST_METHOD':'POST','QUERY_STRING':'',
                 'CONTENT_TYPE':'application/json','CONTENT_LENGTH':str(len(raw)),
                 'wsgi.input':io.BytesIO(raw),'HTTP_X_HUB_SIGNATURE_256':self.f.f.signature}
        turn={'new':False,'kind':'message','event_digest':self.f.f.f.f.source}
        with patch.dict(os.environ,env,clear=True), \
                patch.object(composition,'ingest',return_value=turn), \
                patch.object(operator,'_post_once') as send, \
                patch.object(self.f.f.f.worker,'run_once') as worker:
            body=b''.join(application(request,lambda status,headers:out.update(status=status),
                calendar_pilot=composition,recipient_handoff=self.h,pilot_queue=queue))
        send.assert_not_called();worker.assert_not_called()
        with self.assertRaises(QueueUnavailable):queue.take()
        return out['status'],body

    def test_wsgi_replay_200_cancels_queue_without_worker_or_provider(self):
        self.assertEqual(self.wsgi_replay(),('200 OK',b'ok'))

    def test_wsgi_uncertain_professional_retains_503_without_resend(self):
        with sqlite3.connect(self.path) as db:
            db.execute("UPDATE nexus_operator_whatsapp_attempts SET state='unknown'")
        self.assertEqual(self.wsgi_replay(),('503 Service Unavailable',b'reconciliation_required'))


if __name__=='__main__':unittest.main()
