"""Offline custody proof tests; scripted rows/receipts, no PG/provider/transport."""
from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime,timedelta,timezone
from types import SimpleNamespace as NS
import hashlib,hmac,json,os,unittest
from threading import Lock
from nexus_adaptacao.family_pilot_pg import _digest,TEST_NUMBER
from nexus_adaptacao.family_ephemeral_recipient import EphemeralRecipientHandoff
from nexus_adaptacao import family_waitlist_handoff_pg as h
from nexus_adaptacao.family_calendar_write_pg import BookingBinding,_encode,finalize_episode
from nexus_adaptacao.calendar_write_candidate import WriteIntent

class Cursor:
    def __init__(self,f):self.f=f;self.rows=[]
    def close(self):pass
    def fetchone(self):return self.rows.pop(0) if self.rows else None
    def fetchall(self):rows=self.rows;self.rows=[];return rows
    def execute(self,sql,args=()):
        f=self.f;self.rows=[]
        if sql.startswith('SELECT j.binding_json'):
            assert args==('clinic',f.acceptance,f.contact)
            self.rows=[(_encode(f.binding),f.journal_state,h.canonical(f.offer),'none','',None,'PAI',True)]
        elif 'FROM nexus_family_waitlist_handoffs' in sql:
            assert args==('clinic','run','op',f.contact)
            self.rows=[tuple(f.row)]
        elif sql.startswith('SELECT event_digest,recorded_at'):
            self.rows=list(f.stamps.items())
        elif sql.startswith('SELECT e.event_digest,r.provider_ref'):
            assert "d.provider_state IN ('delivered','read')" in sql
            clinic,contact,plan,lower,expiry,input_at,*causal=args
            self.rows=[(r['event'],r['ref']) for r in f.receipts if
                r['contact']==contact and r['plan']==plan and r['positive'] and
                lower<=r['at']<min(expiry,input_at) and
                (not causal or r['event']==causal[0] and r['at']<=causal[1])]
        else:raise AssertionError(sql)

class Tests(unittest.TestCase):
    def setUp(self):
        self.key=b'k'*32;self.sender='5511999999999';self.identity='wamid.synthetic.waitlist.replay'
        self.contact=_digest(self.key,'family_contact','clinic',self.sender);self.selection='b'*64
        self.acceptance=_digest(self.key,'family_pilot_event','clinic','message',self.identity,'')
        self.start=datetime(2026,11,2,9,tzinfo=timezone.utc);self.now=self.start+timedelta(seconds=10)
        legacy=h.fingerprint(['clinic',self.contact,'revision','slot'])
        intent=WriteIntent('clinic','calendar','professional','unit',legacy,legacy,'create',self.start+timedelta(hours=1),self.start+timedelta(hours=2))
        self.template=BookingBinding(intent,'slot',self.contact,'0'*64,'0'*64,'revision','read')
        self.original=dict(v=1,id='A'*32,clinic='clinic',contact=self.contact,run='run',operation='op',slot='slot',
            handoff_version=2,purpose='booking_confirmation',created=self.start.isoformat(),
            expires=(self.start+timedelta(seconds=60)).isoformat(),ttl_seconds=60,
            options=[['slot','fixture']],calendar_bindings={'slot':_encode(self.template)})
        self.offer=dict(self.original,selected_at=(self.start+timedelta(seconds=4)).isoformat(),
            waitlist_source=dict(version=2,purpose='booking_confirmation',run='run',operation='op',
                selection_event=self.selection,acceptance_event=self.acceptance,original_offer=self.original,
                original_offer_sha256=h.fingerprint(self.original),acceptance_read_ref='read'))
        self.binding=finalize_episode(self.template,event_digest=self.acceptance,offer_sha256=h.fingerprint(self.offer))
        self.row=[h.canonical(self.original),h.canonical(h.payload(self.original,'select',self.key)),
            h.canonical(h.payload(self.original,'accept',self.key)),'accepted',self.selection,
            self.start+timedelta(seconds=4),'d'*64,'e'*64,self.acceptance,self.start+timedelta(seconds=8),
            self.selection,'f'*64,'read']
        self.stamps={self.selection:self.start+timedelta(seconds=3),self.acceptance:self.start+timedelta(seconds=7)}
        self.receipts=[dict(event='d'*64,ref='e'*64,contact=self.contact,plan=self.row[1],at=self.start+timedelta(seconds=1),positive=True),
            dict(event=self.selection,ref='f'*64,contact=self.contact,plan=self.row[2],at=self.stamps[self.selection],positive=True)]
        @contextmanager
        def connect():yield NS(cursor=lambda:Cursor(self))
        provider=NS(connect=connect,_config=lambda *args:None,episodes_enabled=True)
        self.handoff=h.FamilyWaitlistHandoffPG(waitlist=NS(clinic='clinic',run='run',provider=provider,enabled=True,active=lambda:True),digest_key=self.key,enabled=True,booking_enabled=True)
        self.recipient=object.__new__(EphemeralRecipientHandoff)
        self.recipient._worker=NS(_provider=provider,_composition=NS(_waitlist_handoff=self.handoff),
            _authority=NS(_binding=('fixture','clinic'),_context=NS(expires_at=self.start+timedelta(minutes=2))))
        self.recipient._pid=os.getpid();self.recipient._lock=Lock();self.recipient._entry=None
        self.recipient._clock=lambda:self.now;self.recipient._can_execute=lambda:True
        self.recipient._schedule=lambda *args:NS(cancel=lambda:None)
        self.journal_state='staged'
        self.event={'body':h.code(self.original,'accept',self.key)}
    def check(self):
        self.recipient._recover_waitlist_confirmation(offer=self.offer,binding=self.binding,event=self.event,
            event_id=self.acceptance,contact=self.contact,key=self.key,now=self.now)
    def replay(self):
        raw=json.dumps({'object':'whatsapp_business_account','entry':[{'changes':[{'field':'messages','value':{
            'messaging_product':'whatsapp','metadata':{'phone_number_id':TEST_NUMBER},'messages':[{'from':self.sender,'id':self.identity,
            'type':'interactive','interactive':{'type':'button_reply','button_reply':{'id':self.event['body']}}}]
        }}]}]},separators=(',',':')).encode()
        secret=b'synthetic-meta-secret-0123456789'
        signature='sha256='+hmac.new(secret,raw,hashlib.sha256).hexdigest()
        self.recipient.recover_redelivery(raw=raw,clinic_id='clinic',digest_key=self.key,phone_id=TEST_NUMBER,
            signature=signature,app_secret=secret,routes={'clinic':TEST_NUMBER})
    def test_signed_outer_recovery_retains_same_staged_operation_only(self):
        self.replay();entry=self.recipient._entry
        self.assertEqual(entry['operation'],self.binding.intent.operation_id)
        self.assertEqual(entry['event'],self.acceptance)
        self.assertFalse(self.recipient.permits_write())
        with self.assertRaises(PermissionError):self.replay()
        self.assertIs(self.recipient._entry,entry)
    def test_signed_outer_recovery_unknown_attempted_applied_never_replays(self):
        for state in ('unknown','attempted','applied'):
            self.journal_state=state
            with self.assertRaises(PermissionError):self.replay()
            self.assertIsNone(self.recipient._entry)
    def test_explicit_v2_proof_reacquires_without_any_mutation(self):
        before=deepcopy((self.row,self.receipts,self.stamps));self.check()
        self.assertEqual(before,(self.row,self.receipts,self.stamps))
    def test_v1_interest_or_normal_confirmation_never_falls_back(self):
        old=dict(self.original);old.pop('handoff_version');old.pop('purpose')
        self.event['body']=h.code(old,'accept',self.key)
        with self.assertRaises(PermissionError):self.check()
        self.event['body']='NXS1.'+'a'*64
        with self.assertRaises(PermissionError):self.check()
    def test_missing_or_changed_positive_receipts_rejected(self):
        self.receipts[1]['positive']=False
        with self.assertRaises(PermissionError):self.check()
        self.receipts[1]['positive']=True;self.row[11]='0'*64
        with self.assertRaises(PermissionError):self.check()
    def test_changed_lineage_deadline_event_read_and_payload_rejected(self):
        for field,value in [('acceptance_event','9'*64),('selection_event',self.acceptance),
                            ('acceptance_read_ref','foreign'),('operation','foreign')]:
            original=self.offer['waitlist_source'][field];self.offer['waitlist_source'][field]=value
            with self.assertRaises(PermissionError):self.check()
            self.offer['waitlist_source'][field]=original
        self.row[2]=h.canonical(h.payload(self.original,'select',self.key))
        with self.assertRaises(PermissionError):self.check()
    def test_terminal_invalidated_expired_or_disabled_cannot_reacquire(self):
        for state in ('selected','invalidated','unknown'):
            self.row[3]=state
            with self.assertRaises(PermissionError):self.check()
        self.row[3]='accepted';self.handoff.booking_enabled=False
        with self.assertRaises(PermissionError):self.check()
        self.handoff.booking_enabled=True;self.now=self.start+timedelta(seconds=60)
        with self.assertRaises(PermissionError):self.check()

if __name__=='__main__':unittest.main()
