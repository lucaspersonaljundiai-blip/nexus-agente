"""Eight local tests: canonical sender, synthetic SQL/HTTP/signatures only.
The renderer monkeypatch is TEST ONLY: production sender stays unreachable.
No PG, TLS/SCRAM, 24h policy or durable asynchronous destination custody proof.
"""
from contextlib import contextmanager,ExitStack
from copy import deepcopy
from datetime import datetime,timedelta,timezone
from types import SimpleNamespace as NS
import hashlib,hmac,json,unittest
from unittest.mock import patch
from nexus_adaptacao import family_waitlist_renderer as renderer
from nexus_adaptacao import family_waitlist_handoff_pg as handoff
from nexus_adaptacao import family_pilot_send_once as sendmod,family_pilot_receipts as receipts,family_pilot_buttons as buttons
from nexus_adaptacao import family_pilot_pg as pilot,google_service_scram_pg as service
from nexus_adaptacao.integration_envelope import inspect_signed_webhook

CLINIC='nexus-piloto';SENDER='5511999999999';KEY=b'k'*32;SECRET=b's'*32;PHONE='1368227223044885'
CONTACT=hmac.new(KEY,('family_contact\0'+CLINIC+'\0'+SENDER).encode(),hashlib.sha256).hexdigest()

class Cursor:
 def __init__(self,f):self.f=f;self.rows=[];self.rowcount=0
 def __enter__(self):return self
 def __exit__(self,*a):pass
 def execute(self,sql,args=()):
  f=self.f;s=' '.join(sql.split());f.queries.append(s);self.rows=[];self.rowcount=0
  if 'WHERE FALSE' in s:return
  if s.startswith("SELECT current_user='nexus_pilot_runtime_v1'"):
   assert s.count("'INSERT'")==6 and "'UPDATE'" in s;self.rows=[(f.privileges,)];return
  if s.startswith('SELECT e.reply_text,e.delivery_state,e.reply_payload'):
   clinic,event,contact,*roles=args;e=f.events.get(event)
   if e and clinic==CLINIC and contact==e['contact'] and f.consent and f.role in roles:self.rows=[(e['reply'],e['state'],e['plan'])]
  elif s.startswith("UPDATE nexus_family_pilot_events SET delivery_state='attempted'"):
   e=f.events[args[1]];self.rowcount=int(e['state']=='queued')
   if self.rowcount:e['state']='attempted'
  elif s.startswith('UPDATE nexus_family_pilot_events SET delivery_state=%s'):
   e=f.events[args[2]];self.rowcount=int(e['state']=='attempted')
   if self.rowcount:e['state']=args[0]
  elif s.startswith('SELECT sender_digest, delivery_state'):
   e=f.events.get(args[1]);self.rows=[(e['contact'],e['state'])]if e else []
  elif s.startswith('INSERT INTO nexus_family_reply_refs'):
   f.refs.setdefault(args[:2],args[2]);self.rowcount=1
  elif s.startswith('SELECT event_digest FROM nexus_family_reply_refs'):
   e=f.refs.get(args);self.rows=[(e,)]if e else []
  elif s.startswith('SELECT provider_ref FROM nexus_family_reply_refs'):
   self.rows=[(ref,)for(clinic,ref),event in f.refs.items()if(clinic,event)==args]
  elif s.startswith('INSERT INTO nexus_family_reply_receipts'):
   f.statuses.add(args);self.rowcount=1
  elif s.startswith('SELECT provider_state FROM nexus_family_reply_receipts'):
   self.rows=[(state,)for clinic,ref,state in f.statuses if(clinic,ref)==args]
  elif s.startswith('SELECT e.event_digest,r.provider_ref'):
   assert 'r.event_digest=e.event_digest' in s and "d.provider_state IN ('delivered','read')" in s
   clinic,contact,plan,lower,expires,input_at=args
   for(c,ref),event in f.refs.items():
    e=f.events[event]
    if c==clinic and e['contact']==contact and handoff.canonical(e['plan'])==plan and lower<=e['at']<min(expires,input_at) and e['state']in('attempted','accepted','unknown') and any((c,ref,state)in f.statuses for state in('delivered','read')):
     self.rows.append((event,ref))
  else:raise AssertionError('Unexpected fixture SQL '+s)
 def fetchone(self):return self.rows[0]if self.rows else None
 def fetchall(self):return self.rows

class Tests(unittest.TestCase):
 def setUp(self):
  self.now=datetime(2026,11,2,1,tzinfo=timezone.utc);self.created=self.now;self.events={};self.refs={};self.statuses=set();self.queries=[]
  self.consent=True;self.role='PAI';self.privileges=True;self.http_calls=0;self.commits=0;self.fail_commit=0;self.timeout=False;self.external_attempts=0
  self.offer=dict(v=1,id='A'*32,clinic=CLINIC,contact=CONTACT,run='fixture-run',operation='cancel-op',slot='slot',slot_digest='b'*64,
      created=self.now.isoformat(),expires=(self.now+timedelta(seconds=120)).isoformat(),ttl_seconds=120,options=[['slot','fixture-slot']],calendar_bindings={'slot':'fixture-binding-no-provider'})
  self.plan=handoff.payload(self.offer,'select',KEY)
  self.env={k:'1'for k in('NEXUS_META_FAMILY_PILOT_ENABLED','NEXUS_META_FAMILY_PILOT_SEND_ENABLED','NEXUS_META_FAMILY_SEND_APPROVED','NEXUS_META_FAMILY_INTERACTIVE_BUTTONS_ENABLED')}
  self.env.update(NEXUS_FAMILY_SEND_ALLOWED_ROLE='PAI',NEXUS_META_TEST_PHONE_NUMBER_ID=PHONE,NEXUS_META_EVENT_DIGEST_KEY=KEY.decode(),
      NEXUS_META_ACCESS_TOKEN='fixture-only-not-a-secret-'+'x'*32,NEXUS_META_GRAPH_VERSION='v24.0',NEXUS_META_POSTGRES_DSN='postgresql://offline')
  self.stack=ExitStack();self.addCleanup(self.stack.close)
  for target in('socket.socket','socket.create_connection'):
   self.stack.enter_context(patch(target,side_effect=AssertionError('Real network forbidden')))
  self.stack.enter_context(patch.object(service,'connect_service',side_effect=self.connect))
  self.stack.enter_context(patch.object(sendmod.urllib.request,'build_opener',return_value=self))
  self.addCleanup(lambda:self.assertEqual(self.external_attempts,0))
 @contextmanager
 def connect(self,*a,**kw):
  old=deepcopy((self.events,self.refs,self.statuses))
  try:yield NS(cursor=lambda:Cursor(self))
  except Exception:self.events,self.refs,self.statuses=old;raise
  self.commits+=1
  if self.fail_commit==self.commits:raise TimeoutError('Synthetic commit ACK loss')
 def open(self,request,timeout):
  self.assertTrue(any(e['state']=='attempted'for e in self.events.values()));self.assertGreater(self.commits,0)
  self.http_calls+=1;self.assertEqual(timeout,10);self.last_wire=json.loads(request.data)
  if self.timeout:raise TimeoutError('Synthetic HTTP ambiguity')
  provider='wamid.fixture-'+str(self.http_calls);self.last_provider=provider
  return Response(provider)
 def seam(self):
  # TEST ONLY: production build_prepared_reply_payload is NEVER changed.
  def build(to,reply,plan,*,interactive):
   if interactive is not True:raise PermissionError('Interactive disabled')
   return renderer.render_waitlist_plan(to=to,reply=reply,plan=plan,offer=self.offer,digest_key=KEY,now=self.now,step=plan['step'])
  return patch.object(buttons,'build_prepared_reply_payload',side_effect=build)
 def signed(self,*,body='fixture-inbound',provider='wamid.fixture-input',status=None,recipient=SENDER,signature_ok=True):
  value={'messaging_product':'whatsapp','metadata':{'phone_number_id':PHONE}}
  if status:value['statuses']=[{'recipient_id':recipient,'id':provider,'status':status}]
  else:value['messages']=[{'from':recipient,'id':provider,'type':'interactive','interactive':{'type':'button_reply','button_reply':{'id':body}}}]
  raw=json.dumps({'object':'whatsapp_business_account','entry':[{'changes':[{'field':'messages','value':value}]}]}).encode()
  signature='sha256='+hmac.new(SECRET,raw,hashlib.sha256).hexdigest()
  if not signature_ok:signature='sha256'+'0'*64
  route=inspect_signed_webhook(raw,signature,app_secret=SECRET,clinic_phone_ids={CLINIC:PHONE})
  if route.get('signature_verified')is not True:raise PermissionError('Fixture signature rejected')
  return pilot._parse(raw,phone_id=PHONE)
 def seed(self,event='a'*64,plan=None):
  # Explicit synthetic outgoing fixture. No production emitter is claimed.
  parsed=self.signed();self.assertEqual(parsed['sender'],SENDER)
  self.events[event]=dict(contact=CONTACT,state='queued',plan=deepcopy(plan or self.plan),reply=(plan or self.plan)['text'],at=self.now)
  return event
 def send(self,event='a'*64,**kw):return sendmod.send_prepared_reply_once(self.env,clinic_id=CLINIC,sender=SENDER,event_digest=event,**kw)
 def delivered(self,status='delivered',recipient=SENDER):
  e=self.signed(provider=self.last_provider,status=status,recipient=recipient)
  contact=hmac.new(KEY,('family_contact\0'+CLINIC+'\0'+e['sender']).encode(),hashlib.sha256).hexdigest()
  return receipts.record_verified_receipt(Cursor(self),provider_state=e['status'],clinic_id=CLINIC,phone_id=PHONE,sender_digest=contact,provider_id=e['provider_id'],digest_key=KEY)
 def proof(self):
  self.now+=timedelta(seconds=1)
  adapter=NS(waitlist=NS(clinic=CLINIC))
  return handoff.FamilyWaitlistHandoffPG._delivery(adapter,Cursor(self),CONTACT,self.plan,self.created,self.created+timedelta(seconds=120),self.now)
 def test_01_default_production_renderer_denies_reserved_without_claim_or_http(self):
  self.seed()
  with self.assertRaises(ValueError):self.send()
  self.assertEqual(self.events['a'*64]['state'],'queued');self.assertEqual(self.http_calls,0)
 def test_02_strict_two_renderings_and_no_fallback_or_visible_hmac(self):
  rendered=[]
  for step in('select','accept'):
   plan=handoff.payload(self.offer,step,KEY)
   wire=renderer.render_waitlist_plan(to=SENDER,reply=plan['text'],plan=plan,offer=self.offer,digest_key=KEY,now=self.now,step=step)
   rendered.append(wire);self.assertNotIn('NXW1.',wire['interactive']['body']['text']);self.assertNotIn('offer_id',wire)
   for field in ('text','step','offer_id'):
    bad=deepcopy(plan);bad[field]='tampered'
    with self.assertRaises(ValueError):renderer.render_waitlist_plan(to=SENDER,reply=plan['text'],plan=bad,offer=self.offer,digest_key=KEY,now=self.now,step=step)
  self.assertNotEqual(rendered[0]['interactive']['action'],rendered[1]['interactive']['action'])
  with self.assertRaises(ValueError):renderer.render_waitlist_plan(to='5511888888888',reply=self.plan['text'],plan=self.plan,offer=self.offer,digest_key=KEY,now=self.now,step='select')
 def test_03_existing_sender_acceptance_signed_delivery_and_exact_proof(self):
  self.seed()
  with self.seam():result=self.send()
  self.assertTrue(result['meta_accepted']);self.assertFalse(result['delivery_confirmed']);self.assertFalse(result['retry_allowed'])
  with self.assertRaises(PermissionError):self.proof()
  observed=self.delivered();self.assertTrue(observed['delivery_confirmed']);self.assertEqual(self.proof()[0],'a'*64)
  parsed=self.signed(body=handoff.code(self.offer,'select',KEY),provider='wamid.fixture-selection')
  self.assertEqual(parsed['body'],handoff.code(self.offer,'select',KEY));self.assertEqual(self.http_calls,1)
 def test_04_wrong_recipient_payload_or_signature_receipt_cannot_authorize(self):
  self.seed()
  with self.seam():self.send()
  self.delivered(recipient='5511888888888')
  with self.assertRaises(PermissionError):self.proof()
  with self.assertRaises((ValueError,PermissionError)):self.signed(status='delivered',signature_ok=False)
  self.delivered();self.events['a'*64]['plan']['offer_id']='B'*32
  with self.assertRaises(PermissionError):self.proof()
 def test_05_timeout_is_unknown_no_retry_or_next_recipient(self):
  self.seed();self.timeout=True
  with self.seam():
   result=self.send();self.assertFalse(result['meta_accepted']);self.assertFalse(result['retry_allowed'])
   with self.assertRaises(PermissionError):self.send()
  self.assertEqual(self.events['a'*64]['state'],'unknown');self.assertEqual(self.http_calls,1)
  with self.assertRaises(PermissionError):self.proof()
 def test_06_lost_claim_or_result_ack_never_replays_http(self):
  self.seed();self.fail_commit=1
  with self.seam():
   with self.assertRaises(TimeoutError):self.send()
   with self.assertRaises(PermissionError):self.send()
  self.assertEqual(self.http_calls,0)
  self.seed('b'*64);self.fail_commit=self.commits+2
  with self.seam():
   result=self.send('b'*64);self.assertFalse(result['receipt_link_persisted'])
   with self.assertRaises(PermissionError):self.send('b'*64)
  self.assertEqual(self.http_calls,1)
 def test_07_expiry_consent_privilege_or_fence_blocks_before_effect(self):
  self.seed();self.now+=timedelta(seconds=120)
  with self.seam(),self.assertRaises(ValueError):self.send()
  self.now=self.created;self.consent=False
  with self.seam(),self.assertRaises(PermissionError):self.send()
  self.consent=True;self.privileges=False
  with self.seam(),self.assertRaises(PermissionError):self.send()
  self.privileges=True
  with self.seam():result=self.send(pre_http_check=lambda:False)
  self.assertFalse(result['meta_accepted']);self.assertEqual(self.http_calls,0);self.assertEqual(self.events['a'*64]['state'],'unknown')
 def test_08_second_reserved_plan_sender_contract_and_missing_policy_not_claimed(self):
  plan=handoff.payload(self.offer,'accept',KEY);self.seed(plan=plan)
  with self.seam():self.send()
  self.assertEqual(self.last_wire['interactive']['action']['buttons'][0]['reply'],plan['button'])
  self.assertFalse(self.delivered(status='sent')['delivery_confirmed']);self.assertTrue(self.delivered(status='read')['delivery_confirmed'])
  # No fabricated timestamp/24h/custody assertion: this cut has no such API.
  self.assertFalse(hasattr(renderer,'authorize_send'));self.assertEqual(self.http_calls,1)

class Response:
 status=200
 def __init__(self,provider):self.provider=provider
 def __enter__(self):return self
 def __exit__(self,*a):pass
 def read(self,limit):return json.dumps({'messages':[{'id':self.provider}]}).encode()

if __name__=='__main__':unittest.main()
