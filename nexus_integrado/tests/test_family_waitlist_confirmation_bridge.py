"""Real ingest/consume/sender/status primitives; SQL/READ/HTTP/fence DB doubles.
First offer's delivery is explicit pre-existing synthetic fixture, NOT emitted.
No PG, real provider, live permission or operational-readiness assertion.
"""
from contextlib import contextmanager,ExitStack
from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace as NS
import json,hashlib,hmac,unittest
from unittest.mock import patch
import test_family_waitlist_handoff_pg as hf
import test_family_waitlist_renderer as sf
from nexus_adaptacao import family_waitlist_handoff_pg as hm,family_pilot_pg as pilot
from nexus_adaptacao import family_pilot_send_once as sender,family_pilot_receipts as receipts,google_service_scram_pg as service
from nexus_adaptacao.family_calendar_write_pg import FamilyCalendarWritePG,_decode,_encode
from nexus_adaptacao.family_waitlist_confirmation_bridge import FamilyWaitlistConfirmationBridge
from nexus_adaptacao.pilot_refresh_fence_pg import PostgresPilotRefreshFence
from nexus_adaptacao.integration_envelope import inspect_signed_webhook
C=sf.CLINIC;TO=sf.SENDER;KEY=sf.KEY;PHONE=sf.PHONE;SECRET=sf.SECRET;CONTACT=sf.CONTACT

class Cursor(hf.Cursor):
 def __enter__(self):return self
 def __exit__(self,*a):pass
 def execute(self,sql,args=()):
  f=self.f;t=f.test;s=' '.join(sql.split());self.row=None;self.rows=[];self.rowcount=1
  if 'WHERE FALSE' in s:return
  if s.startswith('SELECT offer_json,session_sha,state'):
   h=f.handoff;self.row=(h['offer'],h['session'],h['state'])if h else None
  elif s.startswith('SELECT offer_json,session_sha,acceptance_payload'):
   h=f.handoff;self.row=(h['offer'],h['session'],h['accept'],h['state'],h['selection'],h['selected'])if h else None
  elif s.startswith('SELECT sender_digest,reply_text,reply_payload'):
   e=t.events.get(args[1]);self.row=(e['contact'],e['reply'],e['plan'],e['state'])if e else None
  elif s.startswith('INSERT INTO nexus_family_waitlist_confirmation_dispatch'):
   clinic,run,op,event,contact,source,sha,expiry,gen=args
   if event in t.dispatch:raise ValueError('fixture duplicate immutable dispatch')
   t.dispatch[event]=(source,sha,expiry,gen,op,contact)
   if t.fail_dispatch:raise ValueError('fixture dispatch insert rollback')
  elif s.startswith('SELECT d.source_time'):
   d=t.dispatch.get(args[3]);h=f.handoff;e=t.events.get(args[3]);self.row=(*d[:4],h['offer'],h['session'],h['accept'],h['state'],h['selection'],h['selected'],e['contact'],e['reply'],e['plan'],e['state'])if d and h and e and d[4:]==(args[2],args[4])else None
  elif s.startswith('SELECT reply_text FROM nexus_family_pilot_events'):
   e=t.events.get(args[1]);self.row=(e['reply'],)if e else None
  elif s.startswith('INSERT INTO nexus_family_pilot_audit')or s.startswith('INSERT INTO nexus_family_pilot_meta_statuses'):pass
  elif s.startswith('INSERT INTO nexus_family_pilot_events'):
   clinic,event,contact,reply,plan,state=args
   if event in t.events:raise ValueError('fixture duplicate input')
   t.events[event]=dict(contact=contact,reply=reply,plan=json.loads(plan)if plan else None,state=state,at=f.now)
   f.events[event]=(contact,f.now)
  elif s.startswith('UPDATE nexus_family_pilot_contacts'):
   f.contacts[args[1]]=(f.contacts[args[1]][0],False);t.consent=False
  elif s.startswith('SELECT e.event_digest,r.provider_ref'):
   clinic,contact,plan,lower,expires,input_at,*causal=args
   for(c,ref),event in t.refs.items():
    e=t.events[event]
    if c==clinic and e['contact']==contact and hm.canonical(e['plan'])==plan and lower<=e['at']<min(expires,input_at) and e['state']in('attempted','accepted','unknown') and any((c,ref,state)in t.statuses for state in('delivered','read')) and(not causal or(event==causal[0]and e['at']<=causal[1])):
     self.rows.append((event,ref))
  elif s.startswith(('SELECT current_user=','SELECT e.reply_text,e.delivery_state','UPDATE nexus_family_pilot_events','SELECT sender_digest, delivery_state','INSERT INTO nexus_family_reply_refs','SELECT event_digest FROM nexus_family_reply_refs','SELECT provider_ref FROM nexus_family_reply_refs','INSERT INTO nexus_family_reply_receipts','SELECT provider_state FROM nexus_family_reply_receipts')):
   cur=sf.Cursor(t);cur.execute(sql,args);self.rows=cur.rows;self.row=cur.fetchone();self.rowcount=cur.rowcount
  else:return super().execute(sql,args)

class Tests(unittest.TestCase):
 def setUp(self):
  fixture=hf.Tests();fixture.setUp();self.addCleanup(fixture.doCleanups);self.f=fixture.f;f=self.f;f.test=self
  old=f.contact;f.contact=CONTACT;f.contacts={CONTACT:('PAI',True)};f.entries={CONTACT:f.entries.pop(old)}
  f.adapter.clinic=C;f.config.clinic_id=C
  def refresh(clinic,active):
   self.assertEqual(clinic,C);self.assertEqual(f.transactions,0);self.assertTrue(active());f.started=f.now;return f.evidence
  f.adapter.refresh=refresh
  p=f.prepared['op'];p['contact']=CONTACT;b=_decode(p['binding']);p['binding']=_encode(replace(b,contact_digest=CONTACT,intent=replace(b.intent,clinic_id=C)))
  f.events[p['source']]=(CONTACT,f.now);f.entries[CONTACT]['sha']=f.configuration[2]
  self.a=fixture.a;self.events={};self.refs={};self.statuses=set();self.dispatch={};self.queries=[]
  self.role='PAI';self.consent=True;self.privileges=True;self.fail_dispatch=False;self.fail_ack=False;self.http_calls=0;self.commits=0;self.timeout=False;self.fence_state='RUNNING';self.generation=1;self.before_effect=None
  self.stack=ExitStack();self.addCleanup(self.stack.close)
  for target in('socket.socket','socket.create_connection','psycopg.connect','psycopg.Connection.connect'):
   guard=self.stack.enter_context(patch(target,side_effect=AssertionError('Real I/O forbidden')));self.addCleanup(guard.assert_not_called)
  @contextmanager
  def connect(*args,**kwargs):
   old=deepcopy((f.entries,f.prepared,f.handoff,f.events,self.events,self.refs,self.statuses,self.dispatch,f.contacts));f.transactions+=1
   try:yield NS(cursor=lambda:Cursor(f))
   except Exception:(f.entries,f.prepared,f.handoff,f.events,self.events,self.refs,self.statuses,self.dispatch,f.contacts)=old;raise
   finally:f.transactions-=1
   self.commits+=1
   if self.fail_ack:self.fail_ack=False;raise TimeoutError('Synthetic lost commit ACK')
  f.connect=connect;self.stack.enter_context(patch.object(service,'connect_service',side_effect=connect))
  self.stack.enter_context(patch.object(sender.urllib.request,'build_opener',return_value=self))
  self.gate=PostgresPilotRefreshFence(connect=connect,group_id=b'g'*32,clinic_id=C,run_id=f.run,principal='nexus_pilot_runtime_v1',enabled=True)
  # Concrete gate/local operation; metadata query is a TEST ONLY SQL fixture.
  self.gate._local.token=('f'*64,1)
  self.gate.snapshot=lambda:dict(generation=self.generation,state=self.fence_state,run_id=f.run,group_id=b'g'*32,
        database_now=f.now,refresh_ready_until=f.now+timedelta(seconds=30),closes_at=f.closes,authority_until=f.closes)
  self.bridge=FamilyWaitlistConfirmationBridge(handoff=self.a,admission=self.gate,enabled=True)
  self.adapter=FamilyCalendarWritePG(connect,lambda *a:None,lambda *a:None,enabled=True)
  self.env={k:'1'for k in('NEXUS_META_FAMILY_PILOT_ENABLED','NEXUS_META_FAMILY_PILOT_SEND_ENABLED','NEXUS_META_FAMILY_SEND_APPROVED','NEXUS_META_FAMILY_INTERACTIVE_BUTTONS_ENABLED')}
  self.env.update(NEXUS_FAMILY_SEND_ALLOWED_ROLE='PAI',NEXUS_META_TEST_PHONE_NUMBER_ID=PHONE,NEXUS_META_EVENT_DIGEST_KEY=KEY.decode(),NEXUS_META_ACCESS_TOKEN='fixture-only-'+'x'*40,NEXUS_META_GRAPH_VERSION='v24.0',NEXUS_META_POSTGRES_DSN='postgresql://offline')
  self.assertEqual(self.a.tick(),1);self.offer=json.loads(f.handoff['offer'])
  # First offer delivery is explicitly seeded: this cut cannot emit it.
  first='d'*64;plan=hm.payload(self.offer,'select',KEY);self.events[first]=dict(contact=CONTACT,reply=plan['text'],plan=plan,state='accepted',at=f.now)
  ref=receipts._identity(clinic_id=C,phone_id=PHONE,sender_digest=CONTACT,provider_id='wamid.fixture-first',digest_key=KEY)
  self.refs[(C,ref)]=first;self.statuses.add((C,ref,'delivered'))
 def raw(self,body=None,identity='wamid.fixture-select',timestamp='current',status=None):
  v={'messaging_product':'whatsapp','metadata':{'phone_number_id':PHONE}}
  if status:v['statuses']=[{'recipient_id':TO,'id':identity,'status':status}]
  else:
   msg={'from':TO,'id':identity,'type':'interactive','interactive':{'type':'button_reply','button_reply':{'id':body or hm.code(self.offer,'select',KEY)}}}
   if timestamp is not None:msg['timestamp']=str(int(self.f.now.timestamp()))if timestamp=='current'else timestamp
   v['messages']=[msg]
  return json.dumps({'object':'whatsapp_business_account','entry':[{'changes':[{'field':'messages','value':v}]}]}).encode()
 def ingest(self,raw,bridge=True):
  sig='sha256='+hmac.new(SECRET,raw,hashlib.sha256).hexdigest()
  route=inspect_signed_webhook(raw,sig,app_secret=SECRET,clinic_phone_ids={C:PHONE});self.assertTrue(route['signature_verified'])
  return pilot.ingest_pilot_message(raw,clinic_id=C,digest_key=KEY,test_phone_number_id=PHONE,dsn='postgresql://offline',offer_ttl_seconds=300,
    calendar_enabled=True,calendar_provider=self.f.provider,calendar_adapter=self.adapter,waitlist_adapter=self.f.adapter,
    waitlist_handoff=self.a,waitlist_bridge=self.bridge if bridge else None)
 def select(self,**kwargs):
  self.f.now+=timedelta(seconds=2);self.f.started=self.f.now
  return self.ingest(self.raw(**kwargs))
 def send(self,turn):
  return sender.send_prepared_reply_once(self.env,clinic_id=C,sender=turn['sender'],event_digest=turn['event_digest'],waitlist_bridge=self.bridge)
 def open(self,request,timeout):
  self.assertTrue(any(e['state']=='attempted'for e in self.events.values()));self.assertGreater(self.commits,0)
  self.http_calls+=1;self.wire=json.loads(request.data)
  if self.timeout:raise TimeoutError('Synthetic HTTP uncertainty')
  return sf.Response('wamid.fixture-confirmation')
 def test_01_real_ingest_consume_sender_signed_status_then_accept(self):
  turn=self.select();event=turn['event_digest'];self.assertEqual(self.f.handoff['selection'],event)
  self.assertEqual(self.events[event]['state'],'queued');self.assertEqual(self.events[event]['plan'],json.loads(self.f.handoff['accept']))
  result=self.send(turn);self.assertTrue(result['meta_accepted']);self.assertFalse(result['delivery_confirmed']);self.assertEqual(self.http_calls,1)
  self.f.now+=timedelta(seconds=1);self.f.started=self.f.now
  raw=self.raw(hm.code(self.offer,'accept',KEY),'wamid.fixture-accept')
  with self.assertRaises(PermissionError):self.ingest(raw)
  self.ingest(self.raw(identity='wamid.fixture-confirmation',status='delivered'))
  result=self.ingest(raw);self.assertEqual(self.f.handoff['state'],'accepted');self.assertIsNone(result['reply']);self.assertEqual(self.http_calls,1)
  self.assertEqual(self.events[event]['state'],'accepted');self.assertFalse(any('INSERT INTO nexus_family_calendar_writes' in s for s in self.queries))
 def test_02_default_off_no_queued_confirmation_or_sender_authority(self):
  self.f.now+=timedelta(seconds=2);self.f.started=self.f.now;turn=self.ingest(self.raw(timestamp=None),bridge=False)
  self.assertIsNone(turn['reply']);self.assertEqual(self.events[turn['event_digest']]['state'],'none');self.assertFalse(self.dispatch)
  self.bridge.enabled=False
  with self.assertRaises(PermissionError):self.bridge.authorize(Cursor(self.f),clinic=C,sender=TO,event=turn['event_digest'],state='queued')
  self.assertEqual(self.http_calls,0)
 def test_03_bad_source_timestamp_never_commits_input_or_renews_policy(self):
  for value in(None,'bad',True,str(int(self.f.now.timestamp())-301),str(int(self.f.now.timestamp())+100)):
   with self.subTest(timestamp=value),self.assertRaises(PermissionError):self.select(timestamp=value)
   self.assertEqual(len(self.events),1);self.assertFalse(self.dispatch);self.assertEqual(self.f.handoff['state'],'planned')
  turn=self.select();before=deepcopy(self.dispatch);self.f.now+=timedelta(seconds=1)
  duplicate=self.ingest(self.raw())
  self.assertFalse(duplicate['new']);self.assertEqual(self.dispatch,before)
 def test_04_preview_cannot_escape_proof_or_dispatch_rollback(self):
  saved=deepcopy(self.statuses);self.statuses.clear()
  with self.assertRaises(PermissionError):self.select()
  self.assertEqual(len(self.events),1);self.assertEqual(self.f.handoff['state'],'planned');self.assertFalse(self.dispatch)
  self.statuses=saved;self.fail_dispatch=True
  with self.assertRaises(ValueError):self.select()
  self.assertEqual(len(self.events),1);self.assertEqual(self.f.handoff['state'],'planned');self.assertFalse(self.dispatch)
 def test_05_lease_generation_consent_or_deadline_never_send(self):
  turn=self.select();self.gate._local.token=None
  with self.assertRaises(PermissionError):self.send(turn)
  self.gate._local.token=('f'*64,1);self.generation=2
  with self.assertRaises(PermissionError):self.send(turn)
  self.generation=1;self.f.contacts[CONTACT]=('PAI',False)
  with self.assertRaises(PermissionError):self.send(turn)
  self.f.contacts[CONTACT]=('PAI',True);self.f.now=self.dispatch[turn['event_digest']][2]
  with self.assertRaises(PermissionError):self.send(turn)
  self.assertEqual(self.http_calls,0);self.assertEqual(self.events[turn['event_digest']]['state'],'queued')
  self.f.now-=timedelta(seconds=1)
  def slow_callback():self.f.now+=timedelta(seconds=2);return True
  result=sender.send_prepared_reply_once(self.env,clinic_id=C,sender=TO,event_digest=turn['event_digest'],
       waitlist_bridge=self.bridge,pre_http_check=slow_callback)
  self.assertFalse(result['meta_accepted']);self.assertEqual(self.http_calls,0)
  self.assertEqual(self.events[turn['event_digest']]['state'],'unknown')
 def test_06_pre_http_recheck_blocks_after_claim_without_retry(self):
  turn=self.select();original=self.bridge.before_http
  def revoke(**kw):self.fence_state='DRAINING';return original(**kw)
  with patch.object(self.bridge,'before_http',side_effect=revoke):result=self.send(turn)
  self.assertFalse(result['meta_accepted']);self.assertEqual(self.http_calls,0);self.assertEqual(self.events[turn['event_digest']]['state'],'unknown')
  self.fence_state='RUNNING'
  with self.assertRaises(PermissionError):self.send(turn)
 def test_07_timeout_commit_ack_and_replay_do_not_resend(self):
  self.fail_ack=True
  with self.assertRaises(TimeoutError):self.select()
  result=self.ingest(self.raw());self.assertFalse(result['new']);self.assertEqual(self.http_calls,0)
  event=self.f.handoff['selection'];turn=dict(sender=TO,event_digest=event)
  self.timeout=True;result=self.send(turn);self.assertFalse(result['meta_accepted'])
  with self.assertRaises(PermissionError):self.send(turn)
  self.assertEqual(self.http_calls,1);self.assertEqual(self.events[event]['state'],'unknown')
 def test_08_causal_origin_payload_and_strict_post_selection_read(self):
  turn=self.select();self.send(turn);self.ingest(self.raw(identity='wamid.fixture-confirmation',status='read'))
  selected=self.f.handoff['selected'];self.assertLess(self.events[turn['event_digest']]['at'],selected)
  self.f.now+=timedelta(seconds=2);self.f.started=selected;raw=self.raw(hm.code(self.offer,'accept',KEY),'wamid.fixture-accept')
  with self.assertRaises(hm.OfferRefreshRequired):self.ingest(raw)
  self.f.started=self.f.now;self.ingest(raw);self.assertEqual(self.f.handoff['state'],'accepted')
  self.assertIsNone(self.events[pilot._digest(KEY,'family_pilot_event',C,'message','wamid.fixture-accept','')]['plan'])

if __name__=='__main__':unittest.main()
