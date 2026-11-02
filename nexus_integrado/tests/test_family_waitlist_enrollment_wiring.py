"""Signed-ingest hook ordering and dedup with explicit SQL/custody spies only."""
import unittest
from types import SimpleNamespace as NS
import test_family_pilot_calendar_gate as gate

class Tests(unittest.TestCase):
 def test_exact_join_enrolls_same_transaction_once_not_replay_or_consent(self):
  g=gate.CalendarGateTests();g.setUp();self.addCleanup(g.doCleanups);calls=[]
  def record(cur,**kw):
   self.assertIn((g.clinic,kw['event']),cur.event_rows);calls.append(('entry',cur,kw))
  def enroll(cur,**kw):
   self.assertIs(cur,calls[-1][1]);self.assertEqual(calls[-1][0],'entry')
   self.assertEqual(kw['event'],calls[-1][2]['event']);self.assertEqual(kw['parsed']['body'],'ENTRAR NA FILA')
   self.assertEqual(kw['contact'],g.contact);calls.append(('custody',cur,kw))
  adapter=NS(record_action=record,_recipients=NS(enroll=enroll))
  raw=g.raw('ENTRAR NA FILA');g.ingest(raw,waitlist_adapter=adapter)
  self.assertEqual([c[0]for c in calls],['entry','custody'])
  g.ingest(raw,waitlist_adapter=adapter);g.ingest(g.raw('ACEITO'),waitlist_adapter=adapter)
  self.assertEqual(len(calls),2);self.assertFalse(g.cur.bookings)

if __name__=='__main__':unittest.main()

class DeadlineTests(unittest.TestCase):
 def test_persisted_and_communicated_minimum_preparation_window_appointment(self):
  from datetime import timedelta,datetime
  from dataclasses import replace
  import json
  import test_family_waitlist_handoff_pg as hf
  from nexus_adaptacao.family_calendar_write_pg import _decode,_encode
  from nexus_adaptacao.family_waitlist_handoff_pg import payload
  for limiter in ('preparation','window','appointment'):
   with self.subTest(limiter=limiter):
    fixture=hf.Tests();fixture.setUp();self.addCleanup(fixture.doCleanups);f=fixture.f
    expected=f.now+timedelta(seconds=41)
    if limiter=='preparation':f.prepared['op']['expires']=expected
    elif limiter=='window':f.closes=expected
    else:
     b=_decode(f.prepared['op']['binding']);f.prepared['op']['binding']=_encode(replace(b,intent=replace(b.intent,start=expected,end=expected+timedelta(minutes=30))))
    fixture.a.tick();offer=json.loads(f.handoff['offer'])
    self.assertEqual(datetime.fromisoformat(offer['expires']),expected)
    self.assertEqual(f.handoff['expires'],expected)
    self.assertLessEqual(offer['ttl_seconds'],300)
    for step in ('select','accept'):self.assertIn(expected.isoformat(),payload(offer,step,b'k'*32)['text'])
