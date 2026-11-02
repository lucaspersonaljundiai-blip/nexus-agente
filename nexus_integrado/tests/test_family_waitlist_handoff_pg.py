"""Eight focused offline contracts; scripted SQL/READ, NOT PostgreSQL or delivery.

Delivery fixture is explicitly synthetic. No production method creates it.
"""
from contextlib import contextmanager
from copy import deepcopy
from datetime import timedelta
import json,unittest
from types import SimpleNamespace as NS
from unittest.mock import patch
import test_family_waitlist_pg as base
from nexus_adaptacao import family_waitlist_handoff_pg as m
from nexus_adaptacao.family_calendar_write_pg import _decode

class Cursor(base.Cursor):
 def execute(self,sql,args=()):
  f=self.f;s=' '.join(sql.split());self.row=None;self.rows=[];self.rowcount=1
  if 'nexus_family_waitlist_handoffs' in s or s.startswith(('SELECT stage,motive','SELECT state,config_sha','SELECT operation_id,slot_digest','SELECT sender_digest,recorded_at','SELECT e.event_digest,r.provider_ref')):
   f.sql.append(s)
   if s.startswith('SELECT p.contact_digest'):
    self.row=(f.contact,) if f.handoff is None and f.prepared['op']['state']=='prepared' and f.now<f.prepared['op']['expires'] else None
   elif s.startswith('SELECT stage,motive'):self.row=tuple(f.session)
   elif s.startswith('SELECT state,config_sha'):
    e=f.entries.get(args[2]);self.row=(e['state'],e['sha'])if e else None
   elif s.startswith('SELECT operation_id,slot_digest'):
    p=f.prepared.get('op');self.row=('op',p['slot'],p['binding'],f.prepared_at,p['expires'],p['state'])if p and args[2]==p['contact']else None
   elif s.startswith('INSERT INTO nexus_family_waitlist_handoffs'):
    self.rowcount=int(f.handoff is None)
    if self.rowcount:
     clinic,run,op,contact,oid,offer,session,plan,expires=args
     f.handoff=dict(offer=offer,session=session,plan=plan,accept=None,state='planned',selection=None,selected=None,expires=expires)
    if f.after_write:f.after_write()
   elif s.startswith('SELECT offer_json'):
    h=f.handoff;self.row=(h['offer'],h['session'],h['plan'],h['accept'],h['state'],h['selection'],h['selected'])if h else None
   elif s.startswith('SELECT sender_digest,recorded_at'):self.row=f.events.get(args[1])
   elif s.startswith('SELECT e.event_digest,r.provider_ref'):
    # Evaluate actual correlation dimensions from fixture records, not True.
    assert "d.provider_state IN ('delivered','read')" in s and 'r.event_digest=e.event_digest' in s
    clinic,contact,plan,lower,expires,input_at,*causal=args
    self.rows=[(d['event'],d['ref'])for d in f.deliveries if d['clinic']==clinic and d['contact']==contact and d['plan']==plan
       and lower<=d['at']<min(expires,input_at) and d['event_state'] in ('attempted','accepted','unknown')
       and d['correlated'] and d['status'] in ('delivered','read')
       and (not causal or (d['event']==causal[0] and d['at']<=causal[1]))]
   elif s.startswith('UPDATE nexus_family_waitlist_handoffs'):
    h=f.handoff
    if "state='invalidated'" in s:
     if h and h['state']in('planned','selected','accepted'):h['state']='invalidated'
    elif "state='selected'" in s and "SET state='selected'" in s:
     self.rowcount=int(h['state']=='planned')
     if self.rowcount:
      f.now+=timedelta(microseconds=1)
      h.update(state='selected',selection=args[0],selected=f.now,accept=args[3])
    else:
     self.rowcount=int(h['state']=='selected')
     if self.rowcount:h.update(state='accepted',accepted=args[0],read=args[3])
    if f.after_write:f.after_write()
   else:raise AssertionError(s)
  else:super().execute(sql,args)
 def fetchall(self):return self.rows

class Scope(base.Scope):
 def options(self,cur):
  if not self.f.options_enabled:return ()
  return (('fixture',_decode(self.f.prepared['op']['binding'])),)
 def check(self,cur,binding):return self.f.mapping_valid

class Provider(base.Provider):
 @contextmanager
 def __call__(self,clinic,contact):yield Scope(self.f,contact,self)

class Tests(unittest.TestCase):
 def setUp(self):
  self.f=base.Tests();self.f.setUp();self.addCleanup(self.f.doCleanups);f=self.f
  f.contact='a'*64;f.join(f.contact);f.vacancy();f.adapter.tick();f.prepared_at=f.now
  f.provider=Provider(f);f.adapter.provider=f.provider;f.session=['slots',m.MOTIVE['1'],m.VISIT['1'],m.EXAMS['2'],None,None,None]
  f.handoff=None;f.deliveries=[];f.after_write=None;f.mapping_valid=True;f.fail_handoff_ack=False
  @contextmanager
  def connect():
   old=deepcopy((f.entries,f.prepared,f.handoff));f.transactions+=1
   try:yield NS(cursor=lambda:Cursor(f))
   except Exception:f.entries,f.prepared,f.handoff=old;raise
   finally:f.transactions-=1
   if f.fail_handoff_ack and f.handoff:f.fail_handoff_ack=False;raise TimeoutError('lost commit ACK fixture')
  f.connect=connect;self.a=m.FamilyWaitlistHandoffPG(waitlist=f.adapter,digest_key=b'k'*32,enabled=True);f.adapter._handoff=self.a
  proj=patch.object(m,'read_occupancy_v3_in_transaction',return_value=());proj.start();self.addCleanup(proj.stop)
 def plan(self):self.assertEqual(self.a.tick(),1);return json.loads(self.f.handoff['offer'])
 def delivery(self,step='select',**changes):
  f=self.f;offer=json.loads(f.handoff['offer']);f.now+=timedelta(seconds=1)
  row=dict(event=('d'if step=='select'else'e')*64,ref=('f'if step=='select'else'b')*64,clinic='clinic',contact=f.contact,
           plan=m.canonical(m.payload(offer,step,b'k'*32)),at=f.now,event_state='accepted',correlated=True,status='delivered')
  if step=='accept':row.update(event=f.handoff['selection'],at=f.events[f.handoff['selection']][1])
  row.update(changes);f.deliveries.append(row);return row
 def action(self,step='select',event=None,text=None,contact=None):
  f=self.f;offer=json.loads(f.handoff['offer']);f.now+=timedelta(seconds=1);f.started=f.now
  event=event or ('1'if step=='select'else'2')*64;contact=contact or f.contact;f.events[event]=(contact,f.now)
  with f.connect() as conn:return self.a.consume(conn.cursor(),clinic='clinic',contact=contact,event=event,
       text=text or m.code(offer,step,b'k'*32),input_kind='button_reply')
 def test_default_off_and_existing_ingest_no_outbox_or_generic_fallback(self):
  off=m.FamilyWaitlistHandoffPG(waitlist=self.f.adapter,digest_key=b'k'*32);self.assertEqual(off.tick(),0);self.assertIsNone(self.f.handoff)
  import test_family_pilot_calendar_gate as gate
  g=gate.CalendarGateTests();g.setUp();self.addCleanup(g.doCleanups)
  with self.assertRaises(PermissionError):g.ingest(g.raw('NXW1.'+'a'*64))
  self.assertFalse(g.cur.event_rows);self.assertFalse(g.cur.bookings)
  # Real ingest boundary; consume is a spy only to establish post-INSERT order.
  self.f.adapter.provider=g.provider;self.a.key=gate.KEY
  calls=[]
  def consume(cur,**kw):self.assertIn((g.clinic,kw['event']),cur.event_rows);calls.append(kw)
  with patch.object(self.a,'consume',side_effect=consume):
   result=g.ingest(g.raw('NXW1.'+'a'*64,'button_reply'),calendar_provider=self.f.adapter.provider,waitlist_adapter=self.f.adapter,waitlist_handoff=self.a)
  self.assertEqual(len(calls),1);self.assertIsNone(result['reply']);self.assertFalse(g.cur.bookings)
  row=next(iter(g.cur.event_rows.values()));self.assertEqual(row[3],'');self.assertIsNone(row[4]);self.assertEqual(row[5],'none')
 def test_two_distinct_deliveries_and_fresh_read_interest_only(self):
  self.plan();self.delivery();self.assertEqual(self.action(),'selected');selected=self.f.handoff['selected']
  with self.assertRaises(PermissionError):self.action('accept')  # selection receipt cannot prove confirmation delivery
  self.delivery('accept',event='e'*64)  # invented outbound origin is not the signed selection
  with self.assertRaises(PermissionError):self.action('accept')
  self.f.deliveries.pop()
  self.delivery('accept');self.assertLess(self.f.deliveries[-1]['at'],selected)
  f=self.f;f.now+=timedelta(seconds=1);f.events['2'*64]=(f.contact,f.now);f.started=selected
  with f.connect()as conn:
   with self.assertRaises(m.OfferRefreshRequired):self.a.consume(conn.cursor(),clinic='clinic',contact=f.contact,event='2'*64,text=m.code(json.loads(f.handoff['offer']),'accept',self.a.key),input_kind='button_reply')
  self.assertEqual(self.action('accept'),'accepted');self.assertEqual(self.f.session[0],'slots')
  self.assertFalse(any('INSERT INTO nexus_family_pilot_events' in s or 'INSERT INTO nexus_family_calendar_writes' in s for s in f.sql))
 def test_missing_uncorrelated_sent_wrong_payload_or_patient_cannot_consume(self):
  self.plan()
  with self.assertRaises(PermissionError):self.action()
  for changes in ({'status':'sent'},{'correlated':False},{'contact':'c'*64},{'plan':'{}'},{'clinic':'foreign'}):
   self.f.deliveries=[];self.delivery(**changes)
   with self.assertRaises(PermissionError):self.action()
   self.assertEqual(self.f.handoff['state'],'planned')
 def test_foreign_generic_wrong_step_session_drift_and_stale_rejected(self):
  offer=self.plan();self.delivery()
  for text in ('ACEITO',m.code(offer,'accept',self.a.key),'NXW1.'+'0'*64):
   with self.assertRaises(PermissionError):self.action(text=text)
  with self.assertRaises(PermissionError):self.action(contact='c'*64)
  self.f.session[1]=m.MOTIVE['2']
  with self.assertRaises(PermissionError):self.action()
  self.f.session[1]=m.MOTIVE['1'];self.f.now=self.f.handoff['expires']
  with self.assertRaises(PermissionError):self.action()
 def test_revocation_and_parar_invalidate_without_read_or_new_attempt(self):
  self.plan();self.delivery();self.f.contacts[self.f.contact]=('MAE',False)
  with self.assertRaises(PermissionError):self.action()
  self.f.fail_read=True;self.f.events['3'*64]=(self.f.contact,self.f.now)
  with self.f.connect()as conn:self.f.adapter.record_action(conn.cursor(),clinic='clinic',contact=self.f.contact,event='3'*64,action='PARAR')
  self.assertEqual(self.f.handoff['state'],'invalidated');self.assertEqual(self.a.tick(),0)
 def test_fresh_unavailable_and_mapping_changed_rollback(self):
  self.plan();self.delivery();self.f.options_enabled=False
  with self.assertRaises(PermissionError):self.action()
  self.assertEqual(self.f.handoff['state'],'planned');self.f.options_enabled=True;self.f.mapping_valid=False
  with self.assertRaises(PermissionError):self.action()
  self.assertEqual(self.f.handoff['state'],'planned')
 def test_two_contenders_replay_and_commit_unknown_do_not_replace(self):
  self.f.fail_handoff_ack=True
  with self.assertRaises(TimeoutError):self.a.tick()
  original=deepcopy(self.f.handoff);self.assertEqual(self.a.tick(),0);self.assertEqual(self.f.handoff,original)
  self.delivery();self.assertEqual(self.action(),'selected')
  with self.assertRaises(PermissionError):self.action(event='4'*64)
  self.assertEqual(self.f.handoff['selection'],'1'*64)
  self.delivery('accept');self.f.fail_handoff_ack=True
  with self.assertRaises(TimeoutError):self.action('accept')
  self.assertEqual(self.f.handoff['state'],'accepted')
  with self.assertRaises(PermissionError):self.action('accept',event='5'*64)
  self.assertEqual(self.a.tick(),0)
 def test_deadline_crossing_write_wait_rolls_back_and_unknown_is_terminal(self):
  self.plan();self.delivery();self.f.after_write=lambda:setattr(self.f,'now',self.f.handoff['expires'])
  with self.assertRaises(PermissionError):self.action()
  self.assertEqual(self.f.handoff['state'],'planned');self.f.after_write=None
  self.f.handoff['state']='unknown';self.assertEqual(self.a.tick(),0)
  with self.assertRaises(PermissionError):self.action()

if __name__=='__main__':unittest.main()
