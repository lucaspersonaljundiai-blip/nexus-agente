"""Offline contract/DBAPI doubles. No PostgreSQL, recipient lookup or HTTP real."""
import hashlib,hmac,json,unittest
from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
from unittest.mock import patch
import test_family_briefing_pg as fixture
from nexus_adaptacao import family_doctor_briefing_delivery as m

KEY=b'synthetic-doctor-briefing-key-1234567890'
PHONE='5511999999999'

class Cursor(fixture.Cursor):
    def __init__(self,test,connection):super().__init__(test.bp.f,test.bp);self.delivery=test;self.connection=connection
    def __enter__(self):return self
    def __exit__(self,*args):self.close()
    def execute(self,sql,args=()):
        d=self.delivery;self.rowcount=1;self.result=None
        if sql==m._LOCK:
            d.locked=not d.busy;self.result=(d.locked,)
        elif sql==m._UNLOCK:d.locked=False;self.result=(True,)
        elif sql.startswith('SELECT authorized,consent_confirmed'):
            assert args==('clinic','professional',d.digest,m.PURPOSE)
            self.result=d.policy
        elif sql.startswith('SELECT sender_digest,reply_text,reply_payload,delivery_state'):
            r=d.bp.queue.get(args[1])
            self.result=(d.digest,r['text'],r['payload'],r['state']) if r else None
        elif sql.startswith('SELECT event_digest FROM nexus_family_pilot_events'):
            if "event_digest<>%s" in sql:self.result=('prior',) if d.prior_attempt else None
            else:
                eligible=[k for k,v in d.bp.queue.items() if v['state']=='queued']
                self.result=(eligible[0],) if eligible else None
        elif sql.startswith('INSERT INTO nexus_family_pilot_events'):
            clinic,identity,doctor,text,payload=args
            assert doctor==d.digest
            self.rowcount=int(identity not in d.bp.queue)
            if self.rowcount:d.bp.queue[identity]=dict(text=text,payload=json.loads(payload),state='queued')
        elif sql.startswith("UPDATE nexus_family_pilot_events SET delivery_state="):
            if "SET delivery_state='attempted'" in sql:clinic,event=args;target='attempted';expected='queued'
            else:target,clinic,event=args;expected='attempted'
            row=d.bp.queue[event];self.rowcount=int(row['state']==expected)
            if self.rowcount:row['state']=target
        elif 'WHERE FALSE' in sql and 'nexus_family_reply_' in sql:pass
        else:super().execute(sql,args)

class Connection:
    autocommit=False
    def __init__(self,test):self.test=test;self.snapshot=deepcopy(test.bp.queue);self.closed=False
    def cursor(self):return Cursor(self.test,self)
    def commit(self):
        t=self.test;t.commits+=1;self.snapshot=deepcopy(t.bp.queue)
        if t.commits==t.fail_commit:raise OSError('Synthetic lost commit ACK')
        if t.after_claim and any(r['state']=='attempted' for r in t.bp.queue.values()):
            callback=t.after_claim;t.after_claim=None;callback()
    def rollback(self):self.test.bp.queue=deepcopy(self.snapshot)
    def close(self):self.closed=True;self.test.locked=False
    def __enter__(self):return self
    def __exit__(self,typ,*args):
        try:self.rollback() if typ else self.commit()
        finally:self.close()

class Tests(unittest.TestCase):
    def setUp(self):
        self.bp=fixture.Tests();self.bp.setUp();self.addCleanup(self.bp.doCleanups)
        self.digest=hmac.new(KEY,('family_contact\0clinic\0'+PHONE).encode(),hashlib.sha256).hexdigest()
        self.bp.adapter.doctor=self.digest
        self.locked=False;self.busy=False;self.commits=0;self.fail_commit=None;self.after_claim=None;self.prior_attempt=False
        self.policy=(True,True,self.bp.f.now+timedelta(hours=1),1,'synthetic-approval')
        self.sent=[];self.timeout=False;self.connections=[]
        def connect():
            conn=Connection(self);self.connections.append(conn);return conn
        self.bp.f.engine.provider.connect=connect
        self.recipient=m.DoctorRecipient('clinic','professional',self.digest,m.PURPOSE,PHONE)
        def transport(recipient,text,**kw):
            self.assertTrue(self.locked)
            self.assertEqual(kw,{'timeout_seconds':5})
            self.assertTrue(all(r['state']=='attempted' for r in self.bp.queue.values()))
            self.assertEqual(len(text.splitlines()),3)
            self.sent.append(text)
            if self.timeout:raise TimeoutError('Synthetic ambiguity')
            return 'wamid.synthetic.doctor'
        self.adapter=m.DoctorBriefingDelivery(preparer=self.bp.adapter,
            resolve_recipient=lambda *a:self.recipient,transport=transport,digest_key=KEY,enabled=True)
        self.bp.adapter.tick();self.event=next(iter(self.bp.queue));self.commits=0
        self.receipts=patch.object(m,'bind_accepted_reply',return_value={'delivery_confirmed':False})
        self.bind=self.receipts.start();self.addCleanup(self.receipts.stop)
    def deliver(self):return self.adapter.deliver(self.event)
    def test_specific_policy_minimal_body_commit_and_single_attempt(self):
        self.assertEqual(self.deliver(),m.BriefingDeliveryResult('accepted',True))
        self.assertEqual(len(self.sent),1);self.bind.assert_called_once()
        self.assertEqual(self.deliver().state,'reconciliation_required');self.assertEqual(len(self.sent),1)
        self.assertFalse(self.locked);self.assertTrue(all(c.closed for c in self.connections))
        self.assertNotIn(PHONE,repr(self.recipient));self.assertNotIn(PHONE,repr(self.adapter))
    def test_absent_or_patient_only_or_expired_consent_is_never_authority(self):
        original=self.policy
        for policy in (None,(False,True,*original[2:]),(True,False,*original[2:]),
                       (True,True,self.bp.f.now,1,'approval')):
            self.policy=policy
            self.assertEqual(self.deliver().state,'reconciliation_required')
            self.assertEqual(self.bp.queue[self.event]['state'],'queued');self.assertEqual(self.sent,[])
        self.policy=original;self.bp.f.viewer=('PAI',True)
        self.assertEqual(self.deliver().state,'reconciliation_required');self.assertEqual(self.sent,[])
    def test_wrong_address_professional_or_purpose_never_claims(self):
        original=self.recipient
        for recipient in (replace(original,phone='5511888888888'),replace(original,professional='other'),replace(original,purpose='patient_confirmation')):
            self.recipient=recipient
            self.assertEqual(self.deliver().state,'reconciliation_required')
            self.assertEqual(self.bp.queue[self.event]['state'],'queued');self.assertEqual(self.sent,[])
    def test_unknown_never_reemits_or_reopens(self):
        self.timeout=True
        self.assertEqual(self.deliver(),m.BriefingDeliveryResult('unknown',True))
        self.assertEqual(self.deliver().state,'reconciliation_required')
        self.assertEqual(len(self.sent),1);self.bind.assert_not_called()
        self.assertEqual(self.bp.queue[self.event]['state'],'unknown')
    def test_commit_ack_loss_before_transport_never_sends(self):
        self.fail_commit=1
        self.assertEqual(self.deliver().state,'reconciliation_required')
        self.assertEqual(self.bp.queue[self.event]['state'],'attempted');self.assertEqual(self.sent,[])
        self.assertEqual(self.deliver().state,'reconciliation_required');self.assertEqual(self.sent,[])
    def test_commit_ack_loss_after_transport_never_repeats(self):
        self.fail_commit=2
        self.assertEqual(self.deliver().state,'reconciliation_required')
        self.assertEqual(len(self.sent),1)
        self.assertEqual(self.deliver().state,'reconciliation_required');self.assertEqual(len(self.sent),1)
    def test_pending_or_cancelled_or_changed_time_not_sent(self):
        original=deepcopy(self.bp.f.book)
        for field,value in (('active',False),('pending','change'),('starts',original['starts']+timedelta(hours=1))):
            self.bp.f.book[field]=value
            self.assertEqual(self.deliver().state,'reconciliation_required');self.assertEqual(self.sent,[])
            self.bp.f.book=deepcopy(original)
    def test_revalidation_after_claim_and_previous_attempt_blocked(self):
        self.after_claim=lambda:setattr(self,'policy',(False,*self.policy[1:]))
        self.assertEqual(self.deliver().state,'reconciliation_required');self.assertEqual(self.sent,[])
        self.assertEqual(self.bp.queue[self.event]['state'],'attempted')
    def test_busy_disabled_or_earlier_revision_attempt_never_sends(self):
        self.adapter.enabled=False;self.assertEqual(self.deliver().state,'disabled')
        self.adapter.enabled=True;self.busy=True
        self.assertEqual(self.deliver().state,'reconciliation_required')
        self.busy=False;self.prior_attempt=True
        self.assertEqual(self.deliver().state,'reconciliation_required');self.assertEqual(self.sent,[])
    def test_drain_only_queued_and_stops_after_acceptance(self):
        self.assertEqual(self.adapter.drain_once().state,'accepted')
        self.assertEqual(self.adapter.drain_once().state,'empty');self.assertEqual(len(self.sent),1)

    def test_slow_recipient_cannot_authorize_send_past_consultation(self):
        calls=[]
        def resolve(*args):
            calls.append(1)
            if len(calls)==2:self.bp.f.now=self.bp.f.ref.starts_at-timedelta(seconds=1)
            return self.recipient
        self.adapter.resolve=resolve
        self.assertEqual(self.deliver().state,'reconciliation_required')
        self.assertEqual(self.sent,[]);self.assertEqual(self.bp.queue[self.event]['state'],'attempted')
