"""Offline real ingest + handoff + journal staging; SQL/provider boundary doubles.

Actual episode admission executes against scripted SQL and an empty projected
occupancy fixture. Provider mapping/READ/revalidation and owner prepare are
explicit fixture boundaries, not PG locking, owner-source acceptance or E2E.
All mutable fixture stores roll back together, including post-INSERT failures.
First delivery is seeded; second response uses existing sender/status primitives.
"""
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import replace
from datetime import datetime,timedelta
from types import SimpleNamespace as NS
import hashlib,json,unittest
from unittest.mock import patch
import test_family_waitlist_confirmation_bridge as bridge_fixture
import test_family_waitlist_handoff_pg as handoff_fixture
from nexus_adaptacao import family_waitlist_handoff_pg as handoff
from nexus_adaptacao import family_pilot_receipts as receipts
from nexus_adaptacao import google_service_scram_pg as service
from nexus_adaptacao.family_calendar_write_pg import _encode,_decode,_canonical,_episode_template,finalize_episode
from nexus_adaptacao.pilot_shared_create_authority_pg import _Scope,SharedCreateRejected
from nexus_adaptacao.pilot_occupancy_evidence_v3 import OccupancyV3
C=bridge_fixture.C; CONTACT=bridge_fixture.CONTACT; KEY=bridge_fixture.KEY; PHONE=bridge_fixture.PHONE


class Cursor(bridge_fixture.Cursor):
 def execute(self,sql,args=()):
  f=self.f;t=f.test;s=' '.join(sql.split());self.row=None;self.rows=[];self.rowcount=1
  t.all_sql.append(s)
  if s.startswith('SELECT consent_confirmed,role'):
   role,consent=f.contacts[args[1]];self.row=(consent,role)
  elif s.startswith('SELECT b.episode_id,b.confirmation_event_digest'):
   self.rows=list(t.prior_rows)+[(b['episode'],b['event'],None,None,None,None,None,None,None,None,None,None) for b in t.bookings.values()]
  elif s.startswith('INSERT INTO nexus_family_pilot_sessions'):pass
  elif s.startswith('UPDATE nexus_family_pilot_sessions'):
   self.assert_context(args[-2:]);f.session=list(args[:7])
  elif s.startswith('SELECT opens_at,closes_at FROM'):self.row=(f.opens,f.closes)
  elif s.startswith(('SAVEPOINT ','RELEASE SAVEPOINT ','ROLLBACK TO SAVEPOINT ')):pass
  elif s.startswith('INSERT INTO nexus_family_pilot_bookings'):
   self.assert_context((args[0],args[2]));assert ',episode_id)' in s
   clinic,slot,contact,motive,visit,exams,exam,event,offer,episode=args[:10]
   assert event not in t.bookings
   assert clinic==C and contact==CONTACT and f.contacts[CONTACT][1] is True
   assert f.opens<=f.now<f.closes and f.now<datetime.fromisoformat(args[-1])
   t.bookings[event]=dict(episode=episode,event=event,slot=slot,contact=contact,offer=offer)
  elif s.startswith('SELECT binding_json,state,revision,event_id,etag'):
   self.row=t.journals.get(tuple(args))
  elif s.startswith('SELECT b.confirmation_event_digest'):
   clinic,slot,contact,event=args;b=t.bookings.get(event);e=t.events.get(event)
   if b and e and (clinic,slot,contact)==(C,b['slot'],b['contact']):
    self.row=(event,b['offer'],e['state'],e['reply'],e['plan'])
  elif s.startswith('INSERT INTO nexus_family_calendar_writes'):
   if t.fail_journal:raise RuntimeError('Synthetic post-booking journal failure')
   assert getattr(self,'prepared',False)
   assert args[:2] not in t.journals
   t.journals[args[:2]]=(args[6],'staged',0,None,None)
  elif s.startswith('UPDATE nexus_family_pilot_audit'):pass
  else:return super().execute(sql,args)
 def assert_context(self,value):assert tuple(value)==(C,CONTACT)


class Scope(handoff_fixture.Scope):
 episodes_enabled=True
 def begin(self,cur):cur.begun=True
 def record_selection(self,cur,offer,slot,event,selected_at):
  assert event==self.f.handoff['selection'] and selected_at==self.f.handoff['selected']
  self.f.test.selections[offer['id']]=(slot,event,selected_at)
 def revalidate_selection(self,cur,binding,offer):
  assert self.f.started>datetime.fromisoformat(offer['selected_at'])
  assert self.f.test.selections[offer['id']][0]==binding.slot_id
  self.f.test.revalidations[binding.source_event_digest]=(offer['id'],binding.intent.fingerprint)
  return self.check(cur,binding)
 def check(self,cur,binding):
  expected=_decode(self.f.prepared['op']['binding'])
  return self.f.mapping_valid and _episode_template(binding)==expected
 def admit_episode(self,cur,binding):
  assert getattr(cur,'begun',False)
  owner=_Scope(NS(_limit=100),C,CONTACT)
  with patch.object(owner,'_configuration',return_value=self.f.config),patch.object(owner,'_holds',return_value=self.f.test.occupancy):
   answer=owner.admit_episode(cur,binding)
  self.f.test.admissions.append(binding)
  return answer
 def prepare(self,cur,binding):
  # Explicit fixture owner hook. Real journal _source below still reads the
  # held source, exact offer and event; full owner validator is tested separately.
  assert getattr(cur,'begun',False) and self.check(cur,binding)
  assert self.f.test.revalidations[binding.source_event_digest][1]==binding.intent.fingerprint
  cur.prepared=True

class Provider(handoff_fixture.Provider):
 episodes_enabled=True
 @contextmanager
 def __call__(self,clinic,contact):yield Scope(self.f,contact,self)


class Tests(bridge_fixture.Tests):
 def setUp(self):
  super().setUp();f=self.f
  self.prior_rows=[];self.occupancy=()
  self.bookings={};self.journals={};self.selections={};self.revalidations={};self.admissions=[];self.all_sql=[];self.fail_journal=False
  b=_decode(f.prepared['op']['binding'])
  identity=hashlib.sha256(_canonical([C,CONTACT,b.mapping_revision,b.slot_id]).encode()).hexdigest()
  b=replace(b,intent=replace(b.intent,booking_id=identity,operation_id=identity))
  f.prepared['op']['binding']=_encode(b)
  f.config.revision=b.mapping_revision
  f.config.service.buffer_before_minutes=0;f.config.service.buffer_after_minutes=0
  f.provider=Provider(f);f.adapter.provider=f.provider
  self.a.booking_enabled=True
  @contextmanager
  def connect(*args,**kwargs):
   fields=(f.entries,f.prepared,f.handoff,f.events,self.events,self.refs,self.statuses,self.dispatch,f.contacts,
           f.session,self.bookings,self.journals,self.selections,self.revalidations,self.admissions)
   old=deepcopy(fields);f.transactions+=1
   try:yield NS(cursor=lambda:Cursor(f))
   except BaseException:
    (f.entries,f.prepared,f.handoff,f.events,self.events,self.refs,self.statuses,self.dispatch,f.contacts,
     f.session,self.bookings,self.journals,self.selections,self.revalidations,self.admissions)=old
    raise
   finally:f.transactions-=1
   self.commits+=1
  f.connect=connect
  self.stack.enter_context(patch.object(service,'connect_service',side_effect=connect))
  self.reset_plan(booking=True)
 def reset_plan(self,*,booking):
  f=self.f;self.a.booking_enabled=booking;f.handoff=None
  self.events.clear();self.refs.clear();self.statuses.clear();self.dispatch.clear()
  self.assertEqual(self.a.tick(),1);self.offer=json.loads(f.handoff['offer'])
  first='d'*64;plan=handoff.payload(self.offer,'select',KEY)
  self.events[first]=dict(contact=CONTACT,reply=plan['text'],plan=plan,state='accepted',at=f.now)
  ref=receipts._identity(clinic_id=C,phone_id=PHONE,sender_digest=CONTACT,provider_id='wamid.fixture-first',digest_key=KEY)
  self.refs[(C,ref)]=first;self.statuses.add((C,ref,'delivered'))
 def acceptance(self):
  turn=self.select();self.send(turn)
  self.f.now+=timedelta(seconds=1);self.f.started=self.f.now
  self.ingest(self.raw(identity='wamid.fixture-confirmation',status='delivered'))
  return self.raw(handoff.code(self.offer,'accept',KEY),'wamid.booking-accept')
 def snapshot(self):
  return deepcopy((self.f.handoff,self.f.session,self.events,self.bookings,self.journals,self.selections,self.revalidations,self.admissions))
 def test_v2_real_consume_claim_journal_same_transaction_and_replay(self):
  original=self.f.handoff['offer'];raw=self.acceptance();commits=self.commits
  with patch.object(self.a,'consume',wraps=self.a.consume) as consume,patch.object(self.adapter,'prepare_in_transaction',wraps=self.adapter.prepare_in_transaction) as prepare:
   result=self.ingest(raw)
   consume.assert_called_once();prepare.assert_called_once()
   self.assertIs(consume.call_args.args[0],prepare.call_args.args[0])
  self.assertEqual(self.commits,commits+1)
  self.assertIn('_private_staged',result);self.assertIsNone(result['reply'])
  self.assertEqual(len(self.bookings),1);self.assertEqual(len(self.journals),1)
  binding=self.admissions[0]
  self.assertEqual(_decode(self.journals[(C,binding.intent.operation_id)][0]),binding)
  self.assertEqual(self.bookings[binding.source_event_digest]['episode'],binding.episode_id)
  self.assertEqual(self.f.handoff['offer'],original);self.assertEqual(self.f.handoff['state'],'accepted')
  self.assertEqual(self.f.session[0],'booked')
  event=self.events[binding.source_event_digest]
  self.assertEqual((event['state'],event['reply'],event['plan']),('none','',None))
  before=self.snapshot();self.assertFalse(self.ingest(raw)['new']);self.assertEqual(self.snapshot(),before)
 def test_v1_delivered_interest_cannot_stage_any_booking(self):
  self.reset_plan(booking=False);raw=self.acceptance();result=self.ingest(raw)
  self.assertNotIn('_private_staged',result);self.assertEqual(self.f.handoff['state'],'accepted')
  self.assertFalse(self.bookings);self.assertFalse(self.journals);self.assertFalse(self.admissions)
 def test_post_insert_journal_failure_rolls_back_consumption_and_all_booking_state(self):
  raw=self.acceptance();before=self.snapshot();self.fail_journal=True
  with self.assertRaisesRegex(RuntimeError,'post-booking journal'):self.ingest(raw)
  self.assertEqual(self.snapshot(),before);self.assertEqual(self.f.handoff['state'],'selected')
  self.fail_journal=False;self.assertIn('_private_staged',self.ingest(raw))
 def test_unknown_predecessor_blocks_real_admission_without_new_source(self):
  raw=self.acceptance();template=_decode(self.f.prepared['op']['binding'])
  old=finalize_episode(template,event_digest='e'*64,offer_sha256='f'*64)
  self.prior_rows=[(old.episode_id,old.source_event_digest,_encode(old),'unknown',old.intent.booking_id,
      'unknown',old.intent.professional_id,old.source_event_digest,'held',None,None,None)]
  before=self.snapshot()
  with self.assertRaises(SharedCreateRejected):self.ingest(raw)
  self.assertEqual(self.snapshot(),before);self.assertFalse(self.bookings);self.assertFalse(self.journals)
 def test_overlapping_other_lane_alias_blocks_real_admission(self):
  raw=self.acceptance();b=_decode(self.f.prepared['op']['binding']);i=b.intent
  occupied=OccupancyV3(C,i.professional_id,i.calendar_id,i.unit_id,self.f.config.service.service_id,
      'foreign-booking','foreign-map',i.start+timedelta(minutes=10),i.end+timedelta(minutes=10),0,0)
  self.occupancy=(NS(occupancy=occupied),)
  before=self.snapshot()
  with self.assertRaises(SharedCreateRejected):self.ingest(raw)
  self.assertEqual(self.snapshot(),before);self.assertFalse(self.bookings);self.assertFalse(self.journals)
 def test_no_second_delivery_means_no_booking_consent(self):
  self.select();self.f.now+=timedelta(seconds=1);self.f.started=self.f.now
  before=self.snapshot()
  with self.assertRaises(PermissionError):self.ingest(self.raw(handoff.code(self.offer,'accept',KEY),'wamid.undelivered-accept'))
  self.assertEqual(self.snapshot(),before);self.assertFalse(self.bookings)

for name in vars(bridge_fixture.Tests):
 if name.startswith('test_'):setattr(Tests,name,None)
def load_tests(loader,tests,pattern):return loader.loadTestsFromTestCase(Tests)
if __name__=='__main__':unittest.main()
