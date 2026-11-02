"""New waitlist booking consent protocol; offline scripted receipts/READ only."""
from copy import deepcopy
from datetime import timedelta
import hashlib,json,unittest
from nexus_adaptacao import family_waitlist_handoff_pg as m
from nexus_adaptacao.family_waitlist_renderer import render_waitlist_plan
from nexus_adaptacao.family_pilot_pg import _offer_code,_digest
from test_family_waitlist_handoff_pg import Tests as HandoffFixture

KEY=b'k'*32

class BookingHandoffTests(unittest.TestCase):
 def setUp(self):
  self.fixture=HandoffFixture();self.fixture.setUp();self.addCleanup(self.fixture.doCleanups)
  self.a=self.fixture.a;self.f=self.fixture.f
  self.f.provider.episodes_enabled=True
 def enable(self):self.a.booking_enabled=True
 def complete(self):
  offer=self.fixture.plan();self.fixture.delivery()
  self.assertEqual(self.fixture.action(),'selected')
  self.fixture.delivery('accept')
  return offer,self.fixture.action('accept')
 def test_default_remains_v1_bytes_and_interest_only(self):
  offer=self.fixture.plan();self.assertNotIn('handoff_version',offer)
  domain=m.canonical(['waitlist_handoff_v1',offer['run'],offer['operation'],offer['slot'],'accept'])
  expected='NXW1.'+_offer_code(offer,domain,'confirm',KEY)[5:]
  self.assertEqual(m.code(offer,'accept',KEY),expected)
  self.assertEqual(m.payload(offer,'accept',KEY),{'type':'nexus_waitlist_handoff_v1','offer_id':offer['id'],'step':'accept',
   'text':'Registrar interesse. Nenhuma reserva ou garantia; confirmacao de reserva nao implementada. Prazo absoluto para responder: '+offer['expires']+'. O prazo nao reinicia ao receber a mensagem.',
   'button':{'id':expected,'title':'Aceitar interesse'}})
  self.fixture.delivery();self.fixture.action();self.fixture.delivery('accept')
  self.assertEqual(self.fixture.action('accept'),'accepted')
 def test_enable_does_not_promote_existing_v1_plan(self):
  offer=self.fixture.plan();before=deepcopy(self.f.handoff);self.enable()
  self.assertEqual(m.payload(offer,'select',KEY),json.loads(before['plan']))
  self.fixture.delivery();self.fixture.action();self.fixture.delivery('accept')
  self.assertEqual(self.fixture.action('accept'),'accepted')
  self.assertEqual(self.f.handoff['offer'],before['offer'])
 def test_v2_requires_explicit_episode_capability(self):
  self.enable();self.f.provider.episodes_enabled=False
  with self.assertRaises(PermissionError):self.fixture.plan()
  self.f.provider.episodes_enabled=True;self.fixture.plan();self.fixture.delivery();self.a.booking_enabled=False
  with self.assertRaises(PermissionError):self.fixture.action()
  self.assertEqual(self.f.handoff['state'],'planned')
 def test_v2_two_deliveries_yield_distinct_final_source_without_create(self):
  self.enable();offer,result=self.complete()
  self.assertIs(type(result),m.BookingConfirmation)
  self.assertEqual(self.f.handoff['offer'],m.canonical(offer))
  final=json.loads(result.offer_snapshot);source=final['waitlist_source']
  self.assertEqual(source,dict(version=2,purpose='booking_confirmation',run=offer['run'],operation=offer['operation'],
   selection_event='1'*64,acceptance_event='2'*64,original_offer=offer,
   original_offer_sha256=hashlib.sha256(m.canonical(offer).encode()).hexdigest(),acceptance_read_ref=result.read_ref))
  self.assertEqual((final['id'],final['created'],final['expires']),(offer['id'],offer['created'],offer['expires']))
  self.assertEqual(result.binding.source_event_digest,'0'*64)
  self.assertIsNone(result.binding.episode_id)
  self.assertEqual(result.source_event_digest,'2'*64)
  self.assertEqual(result.selected_at.isoformat(),final['selected_at'])
  self.assertEqual(self.f.session[0],'slots')
  self.assertFalse(any('INSERT INTO nexus_family_calendar_writes' in sql or 'INSERT INTO nexus_family_pilot_bookings' in sql for sql in self.f.sql))
  with self.assertRaises(PermissionError):self.fixture.action('accept',event='3'*64)
 def test_interest_mac_cannot_authorize_booking_protocol(self):
  self.enable();offer=self.fixture.plan();self.fixture.delivery()
  legacy=dict(offer);legacy.pop('handoff_version');legacy.pop('purpose')
  with self.assertRaises(PermissionError):self.fixture.action(text=m.code(legacy,'select',KEY))
  self.assertEqual(self.f.handoff['state'],'planned')
  self.assertTrue(m.code(offer,'select',KEY).startswith('NXW2.'))
  forged=dict(offer,purpose='interest')
  with self.assertRaises(PermissionError):m.code(forged,'select',KEY)
 def test_v2_requires_second_exact_receipt_and_new_read(self):
  self.enable();offer=self.fixture.plan();self.fixture.delivery();self.fixture.action()
  with self.assertRaises(PermissionError):self.fixture.action('accept')
  self.fixture.delivery('accept',event='e'*64)
  with self.assertRaises(PermissionError):self.fixture.action('accept')
  self.f.deliveries.pop();self.fixture.delivery('accept')
  self.f.now+=timedelta(seconds=1);self.f.started=self.f.handoff['selected'];self.f.events['2'*64]=(self.f.contact,self.f.now)
  with self.f.connect()as conn,self.assertRaises(m.OfferRefreshRequired):
   self.a.consume(conn.cursor(),clinic='clinic',contact=self.f.contact,event='2'*64,text=m.code(offer,'accept',KEY),input_kind='button_reply')
  self.assertEqual(self.f.handoff['state'],'selected')
 def test_v2_noncanonical_original_rejected_before_transition(self):
  self.enable();offer=self.fixture.plan();self.fixture.delivery()
  self.f.handoff['offer']=json.dumps(offer,indent=2)
  with self.assertRaises(PermissionError):self.fixture.action()
  self.assertEqual(self.f.handoff['state'],'planned')
 def test_v2_gate_rechecked_after_wait_and_legacy_gate_still_allowed(self):
  self.enable();offer=self.fixture.plan();self.fixture.delivery()
  self.f.after_write=lambda:setattr(self.a,'booking_enabled',False)
  with self.assertRaises(PermissionError):self.fixture.action()
  self.assertEqual(self.f.handoff['state'],'planned')
  with self.assertRaises(PermissionError):self.a._offer_gate(offer)
  legacy=dict(offer);legacy.pop('handoff_version');legacy.pop('purpose')
  self.a._offer_gate(legacy)
 def test_v2_lost_acceptance_ack_does_not_authorize_another_consume(self):
  self.enable();self.fixture.plan();self.fixture.delivery();self.fixture.action();self.fixture.delivery('accept')
  self.f.fail_handoff_ack=True
  with self.assertRaises(TimeoutError):self.fixture.action('accept')
  self.assertEqual(self.f.handoff['state'],'accepted')
  with self.assertRaises(PermissionError):self.fixture.action('accept',event='5'*64)
  self.assertEqual(self.a.tick(),0)
 def test_renderer_explicit_booking_button_no_success_claim(self):
  self.enable();offer=self.fixture.plan();sender='5511999999999'
  offer=dict(offer,contact=_digest(KEY,'family_contact',offer['clinic'],sender))
  plan=m.payload(offer,'accept',KEY)
  wire=render_waitlist_plan(to=sender,reply=plan['text'],plan=plan,offer=offer,digest_key=KEY,now=self.f.now,step='accept')
  self.assertEqual(wire['interactive']['action']['buttons'][0]['reply']['title'],'Confirmar reserva')
  self.assertIn('ainda nao esta confirmada',wire['interactive']['body']['text'])
  with self.assertRaises(ValueError):render_waitlist_plan(to=sender,reply='Reserva confirmada!',plan=plan,offer=offer,digest_key=KEY,now=self.f.now,step='accept')
  wrong=deepcopy(plan);wrong['button']['title']='Aceitar interesse'
  with self.assertRaises(ValueError):render_waitlist_plan(to=sender,reply=plan['text'],plan=wrong,offer=offer,digest_key=KEY,now=self.f.now,step='accept')

 def test_host_booking_gate_default_off_and_dependencies_fail_closed(self):
  import inspect
  from types import SimpleNamespace
  from unittest.mock import patch
  from nexus_adaptacao.family_supervised_host import create_operator_supervised_host as create
  self.assertIs(inspect.signature(create).parameters['waitlist_booking_enabled'].default,False)
  kwargs=dict(google_runtime=None,provider=SimpleNamespace(episodes_enabled=False),authority=None,
      snapshot_reader=None,policies=None,vault=None,transport_factory=None,clock=None,
      capacity=1,enabled=True,waitlist_booking_enabled=True)
  with patch('nexus_adaptacao.family_operator_write_factory.build_operator_write_pilot') as build:
   with self.assertRaisesRegex(ValueError,'episode gates'):create(**kwargs)
   kwargs['provider'].episodes_enabled=True
   with self.assertRaisesRegex(ValueError,'episode gates'):create(**kwargs)
   build.assert_not_called()

def load_tests(loader,tests,pattern):return loader.loadTestsFromTestCase(BookingHandoffTests)
if __name__=='__main__':unittest.main()
