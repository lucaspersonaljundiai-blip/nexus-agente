"""Offline proactive integration: real prepare/sender/receipt/consume, no seed delivery.
SQL, READ/fence and recipient resolve are explicit TEST ONLY doubles. Encryption
and enrollment are covered separately; this file cannot prove PG or live policy.
No production authorize/renderer is monkeypatched, no real sockets or providers.
"""
from contextlib import contextmanager
from copy import deepcopy
from datetime import timedelta
from types import SimpleNamespace as NS
import json,unittest
from unittest.mock import patch
import test_family_waitlist_confirmation_bridge as cf
from nexus_adaptacao import family_pilot_send_once as sender, google_service_scram_pg as service
from nexus_adaptacao.family_waitlist_first_offer_pg import FamilyWaitlistFirstOfferPG
from nexus_adaptacao.family_waitlist_recipient_pg import FamilyWaitlistRecipientPG,RecipientBinding
C,TO,KEY,CONTACT=cf.C,cf.TO,cf.KEY,cf.CONTACT

class Cursor(cf.Cursor):
 def execute(self,sql,args=()):
  f=self.f;t=f.test;s=' '.join(sql.split());self.row=None;self.rows=[];self.rowcount=1
  if s.startswith('SELECT h.contact_digest'):
   self.row=(CONTACT,) if f.handoff['state']=='planned' and not t.first_dispatch else None
  elif s.startswith('SELECT offer_json,session_sha,selection_payload,state'):
   h=f.handoff;self.row=(h['offer'],h['session'],h['plan'],h['state'])
  elif s.startswith('INSERT INTO nexus_family_pilot_events') and 'origin_kind' in s:
   clinic,event,contact,reply,raw=args
   if event in t.events:raise ValueError('Duplicate synthetic DB event')
   t.events[event]=dict(contact=contact,reply=reply,plan=json.loads(raw),state='queued',at=f.now,origin='waitlist_outbound')
  elif s.startswith('INSERT INTO nexus_family_waitlist_first_dispatch'):
   if t.first_dispatch:raise ValueError('Duplicate synthetic DB dispatch')
   clinic,run,op,event,contact,ref,source,sha,expires,generation=args
   t.first_dispatch[event]=(ref,source,sha,expires,generation,op,contact)
  elif s.startswith('SELECT d.recipient_ref'):
   d=t.first_dispatch.get(args[3]);e=t.events.get(args[3])
   if d and e and d[5:]==(args[2],args[4]):
    self.row=(*d[:5],e['contact'],e['reply'],e['plan'],e['state'],e.get('origin','inbound'))
  elif s.startswith('SELECT d.event_digest,d.contact_digest'):
   rows=[(event,d[6]) for event,d in t.first_dispatch.items() if t.events[event]['state']=='queued']
   self.row=rows[0]if rows else None
  else:return super().execute(sql,args)

class Tests(unittest.TestCase):
 raw=cf.Tests.raw
 ingest=cf.Tests.ingest
 select=cf.Tests.select
 send=cf.Tests.send
 def setUp(self):
  cf.Tests.setUp(self)
  # Discard the historical fixture's first delivery. This suite must emit it.
  self.events.clear();self.refs.clear();self.statuses.clear();self.first_dispatch={}
  self.expired_custody=False;self.foreign_custody=False
  f=self.f
  @contextmanager
  def connect(*args,**kwargs):
   old=deepcopy((f.entries,f.prepared,f.handoff,f.events,self.events,self.refs,self.statuses,self.dispatch,f.contacts,self.first_dispatch));f.transactions+=1
   try:yield NS(cursor=lambda:Cursor(f))
   except Exception:
    (f.entries,f.prepared,f.handoff,f.events,self.events,self.refs,self.statuses,self.dispatch,f.contacts,self.first_dispatch)=old
    raise
   finally:f.transactions-=1
   self.commits+=1
  f.connect=connect;self.stack.enter_context(patch.object(service,'connect_service',side_effect=connect))
  # Exact production class, TEST ONLY replacement of encrypted SQL lookup.
  # No bypass of First.authorize, sender claim, renderer, receipt or consume.
  recipients=object.__new__(FamilyWaitlistRecipientPG)
  recipients.waitlist=f.adapter;recipients.key=KEY;recipients.enabled=True
  def resolve(cur,*,clinic,run,contact):
   if (clinic,run,contact)!=(C,f.run,CONTACT)or f.contacts[CONTACT]!=('PAI',True):raise PermissionError('Synthetic custody denied')
   if f.entries[CONTACT]['state'] not in ('active','prepared'):raise PermissionError('Withdrawn synthetic enrollment')
   return RecipientBinding('5511888888888' if self.foreign_custody else TO,'fixture-recipient-ref','a'*64,f.now-timedelta(seconds=10),
        f.now-timedelta(seconds=1)if self.expired_custody else f.closes,f.handoff['session'])
  recipients.resolve=resolve
  self.first=FamilyWaitlistFirstOfferPG(handoff=self.a,admission=self.gate,recipients=recipients,enabled=True)
 def open(self,request,timeout):
  self.assertTrue(any(e['state']=='attempted'for e in self.events.values()));self.assertGreater(self.commits,0)
  self.http_calls+=1;self.wire=json.loads(request.data)
  if self.timeout:raise TimeoutError('Synthetic HTTP uncertainty')
  self.last_provider='wamid.fixture-outbound-'+str(self.http_calls)
  return cf.sf.Response(self.last_provider)
 def receipt(self):self.ingest(self.raw(identity=self.last_provider,status='delivered'))
 def test_first_actual_dispatch_receipt_then_selection_confirmation_accept(self):
  self.assertEqual(self.refs,{});self.assertEqual(self.events,{})
  result=self.first.tick(send_env=self.env)
  self.assertTrue(result['meta_accepted']);self.assertFalse(result['delivery_confirmed']);self.assertEqual(self.http_calls,1)
  event=next(iter(self.first_dispatch));self.assertEqual(self.events[event]['origin'],'waitlist_outbound')
  self.assertIn(self.offer['expires'],self.wire['interactive']['body']['text'])
  with self.assertRaises(PermissionError):self.select()
  self.receipt();turn=self.select();self.assertEqual(self.f.handoff['state'],'selected')
  self.send(turn);self.assertEqual(self.http_calls,2);self.receipt()
  self.f.now+=timedelta(seconds=1);self.f.started=self.f.now
  result=self.ingest(self.raw(cf.hm.code(self.offer,'accept',KEY),'wamid.fixture-accept'))
  self.assertEqual(self.f.handoff['state'],'accepted');self.assertIsNone(result['reply'])
  self.assertEqual(self.http_calls,2)
  with self.assertRaises(PermissionError):self.first.authorize(Cursor(self.f),clinic=C,sender=TO,event=event,state='queued')
 def test_first_refresh_after_handoff_creation_outside_sql(self):
  self.f.started=self.f.now-timedelta(seconds=1)
  original=self.f.adapter.refresh;calls=[]
  def refresh(clinic,active):
   self.assertEqual(self.f.transactions,0);calls.append(clinic)
   return original(clinic,active)
  self.f.adapter.refresh=refresh
  result=self.first.tick(send_env=self.env)
  self.assertTrue(result['meta_accepted']);self.assertEqual(calls,[C]);self.assertEqual(self.http_calls,1)
 def test_unknown_never_retries_or_next_recipient(self):
  self.timeout=True;result=self.first.tick(send_env=self.env)
  self.assertFalse(result['meta_accepted']);self.assertFalse(result['retry_allowed']);event=next(iter(self.first_dispatch))
  self.assertEqual(self.events[event]['state'],'unknown');self.assertIsNone(self.first.tick(send_env=self.env));self.assertEqual(self.http_calls,1)
  with self.assertRaises(PermissionError):sender.send_prepared_reply_once(self.env,clinic_id=C,sender=TO,event_digest=event,waitlist_bridge=self.first)
 def test_off_missing_custody_consent_or_foreign_sender_no_http(self):
  self.first.enabled=False;self.assertIsNone(self.first.tick(send_env=self.env));self.first.enabled=True
  self.expired_custody=True
  with self.assertRaises(PermissionError):self.first.tick(send_env=self.env)
  self.expired_custody=False;self.f.contacts[CONTACT]=('PAI',False)
  with self.assertRaises(PermissionError):self.first.tick(send_env=self.env)
  self.f.contacts[CONTACT]=('PAI',True);self.foreign_custody=True
  with self.assertRaises(PermissionError):self.first.tick(send_env=self.env)
  self.assertEqual(self.http_calls,0)
 def test_origin_payload_and_deadline_tamper_fail_before_claim(self):
  event=self.first.prepare();original=deepcopy(self.events[event])
  for key,value in [('origin','inbound'),('reply','tampered'),('plan',{})]:
   self.events[event][key]=value
   with self.assertRaises(PermissionError):sender.send_prepared_reply_once(self.env,clinic_id=C,sender=TO,event_digest=event,waitlist_bridge=self.first)
   self.events[event]=deepcopy(original)
  self.f.now=self.f.handoff['expires']
  with self.assertRaises(PermissionError):sender.send_prepared_reply_once(self.env,clinic_id=C,sender=TO,event_digest=event,waitlist_bridge=self.first)
  self.assertEqual(self.http_calls,0);self.assertEqual(self.events[event]['state'],'queued')
 def test_revoke_after_claim_becomes_unknown_without_http(self):
  event=self.first.prepare()
  def revoke():self.f.contacts[CONTACT]=('PAI',False);return True
  result=sender.send_prepared_reply_once(self.env,clinic_id=C,sender=TO,event_digest=event,waitlist_bridge=self.first,pre_http_check=revoke)
  self.assertFalse(result['meta_accepted']);self.assertEqual(self.http_calls,0);self.assertEqual(self.events[event]['state'],'unknown')

if __name__=='__main__':unittest.main()
