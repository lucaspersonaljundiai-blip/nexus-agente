"""Local SQL/HTTP doubles, real waitlist decisions; NOT PostgreSQL/transport proof."""
from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime,timedelta,timezone
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock,patch
from nexus_adaptacao import family_waitlist_pg as m
from nexus_adaptacao.calendar_write_candidate import WriteIntent
from nexus_adaptacao.family_calendar_write_pg import BookingBinding

class Cursor:
 def __init__(self,f):self.f=f;self.connection=NS(autocommit=False);self.row=None;self.rows=[];self.rowcount=1
 def execute(self,sql,args=()):
  f=self.f;s=' '.join(sql.split());f.sql.append(s);self.rowcount=1
  if s.startswith('SELECT opens_at,closes_at,duration_seconds,active_run_id'):self.row=(f.opens,f.closes,7200,f.run)
  elif s.startswith('SELECT opens_at,closes_at,duration_seconds FROM'):self.row=(f.opens,f.closes,7200)
  elif s.startswith('SELECT CLOCK_TIMESTAMP'):self.row=(f.now,)
  elif 'pg_advisory_xact_lock' in s:pass
  elif s.startswith('SELECT e.sender_digest,c.role'):
   c=f.contacts.get(args[2]);e=f.events.get(args[1]);self.row=(args[2],*c,e[1]) if c and e and e[0]==args[2] else None
  elif s.startswith('SELECT EXISTS(SELECT 1 FROM nexus_family_calendar_writes'):
   assert "b.booking IS NULL" in s;self.row=(args[1] in f.busy,)
  elif s.startswith('INSERT INTO nexus_family_waitlist_entries'):
   clinic,run,c,event,sha,cal,pro,unit,service=args
   if c not in f.entries:f.entries[c]=dict(source=event,sha=sha,state='active',seq=len(f.entries)+1,withdrawal=None)
   else:self.rowcount=0
  elif s.startswith('UPDATE nexus_family_waitlist_entries'):
   if "state='left'" in s:event,clinic,run,c=args
   else:clinic,run,c=args;event=None
   row=f.entries.get(c);new=s.split("state='")[1].split("'")[0]
   eligible=row and (row['state'] in ('active','prepared') if new=='left' else row['state']=='active')
   self.rowcount=int(bool(eligible))
   if eligible:row.update(state=new,withdrawal=event)
  elif s.startswith('UPDATE nexus_family_waitlist_preparations'):
   for row in f.prepared.values():
    if row['state']!='prepared':continue
    if "state='expired'" in s and row['expires']<=f.now:row['state']='expired'
    if "state='invalidated'" in s and row['contact']==args[2]:row['state']='invalidated'
  elif s.startswith('SELECT contact_digest FROM nexus_family_waitlist_preparations'):
   self.rows=[(r['contact'],)for r in f.prepared.values()if r['state']=='prepared']
  elif s.startswith('SELECT role,consent_confirmed FROM'):self.row=f.contacts.get(args[1])
  elif s.startswith('SELECT EXISTS(SELECT 1 FROM nexus_family_waitlist_vacancies'):self.row=(any(v['state']=='pending'for v in f.vacancies.values()),)
  elif s.startswith('SELECT operation_id,calendar_id'):
   found=next(((k,v)for k,v in f.vacancies.items()if v['state']=='pending'),None)
   self.row=(found[0],*found[1]['shape'])if found else None
  elif s.startswith('SELECT contact_digest,source_event,config_sha'):
   assert 'ORDER BY joined_at,sequence' in s and 'FOR UPDATE' not in s
   self.rows=[(k,v['source'],v['sha'])for k,v in sorted(f.entries.items(),key=lambda kv:kv[1]['seq'])if v['state']=='active']
  elif s.startswith('SELECT source_event,config_sha,state FROM'):
   v=f.entries.get(args[2]);self.row=(v['source'],v['sha'],v['state'])if v else None
  elif s.startswith('SELECT c.role,c.consent_confirmed,e.sender_digest'):
   c=f.contacts.get(args[1]);e=f.events.get(args[2]);self.row=(*c,*e)if c and e else None
  elif s.startswith('INSERT INTO nexus_family_waitlist_preparations'):
   clinic,run,op,c,source,slot,binding,expires=args
   self.rowcount=int(op not in f.prepared and not any(r['contact']==c for r in f.prepared.values()))
   if self.rowcount:f.prepared[op]=dict(contact=c,source=source,slot=slot,binding=binding,expires=expires,state='prepared')
   if f.after_insert:f.after_insert()
  elif s.startswith('UPDATE nexus_family_waitlist_vacancies') and "state='closed'" in s:
   for v in f.vacancies.values():
    if v['state']=='pending' and v['shape'][-2]<=f.now:v['state']='closed'
  elif s.startswith('UPDATE nexus_family_waitlist_vacancies'):
   v=f.vacancies[args[2]];self.rowcount=int(v['state']=='pending')
   if self.rowcount:v['state']='prepared'
  elif s.startswith('INSERT INTO nexus_family_waitlist_vacancies'):
   clinic,run,op,booking,revision,cal,pro,unit,service,start,end,digest=args
   if op not in f.vacancies:f.vacancies[op]=dict(shape=(cal,pro,unit,service,start,end),state='pending',revision=revision,digest=digest)
  else:raise AssertionError('Unexpected SQL '+s)
 def fetchone(self):return self.row
 def fetchmany(self,n):return self.rows[:n]
 def close(self):pass

class Tests(unittest.TestCase):
 def setUp(self):
  self.now=datetime(2026,11,1,12,tzinfo=timezone.utc);self.opens=self.now-timedelta(minutes=1);self.closes=self.opens+timedelta(hours=2);self.run='run'
  self.contacts={};self.events={};self.entries={};self.vacancies={};self.prepared={};self.busy=set();self.sql=[];self.active=True;self.after_insert=None
  self.reads=0;self.transactions=0;self.evidence='read';self.started=self.now;self.fail_read=False;self.fail_ack=False;self.options_enabled=True
  self.config=NS(clinic_id='clinic',calendar_id='calendar',practitioner=NS(professional_id='professional'),unit_id='unit',service=NS(service_id='service'))
  self.configuration=(self.config,'raw','a'*64)
  self.provider=Provider(self);self.adapter=m.FamilyWaitlistPG(provider=self.provider,clinic='clinic',run_id='run',still_active=lambda:self.active,refresh=self.refresh,enabled=True)
  self.projection=patch.object(m,'read_occupancy_v3_in_transaction',return_value=());self.projection.start();self.addCleanup(self.projection.stop)
 def refresh(self,clinic,active):
  self.assertEqual(self.transactions,0);self.assertEqual(clinic,'clinic');self.assertTrue(active())
  if self.fail_read:raise TimeoutError('fixture READ uncertainty')
  self.reads+=1;self.started=self.now;return self.evidence
 @contextmanager
 def connect(self):
  old=deepcopy((self.entries,self.vacancies,self.prepared));self.transactions+=1
  try:yield NS(cursor=lambda:Cursor(self))
  except Exception:self.entries,self.vacancies,self.prepared=old;raise
  finally:self.transactions-=1
  if self.fail_ack and self.prepared:self.fail_ack=False;raise TimeoutError('fixture lost ACK')
 def join(self,c,event=None):
  event=event or c;self.contacts[c]=('MAE',True);self.events[event]=(c,self.now)
  with self.connect() as conn:self.adapter.record_action(conn.cursor(),clinic='clinic',contact=c,event=event,action=m.JOIN)
 def vacancy(self,op='op'):
  self.vacancies[op]=dict(shape=('calendar','professional','unit','service',self.now+timedelta(minutes=20),self.now+timedelta(minutes=50)),state='pending')
 def test_explicit_join_fifo_not_digest_order_single_prepare(self):
  self.join('f'*64);self.join('1'*64);self.vacancy()
  self.assertEqual(self.adapter.tick(),1);self.assertEqual(self.prepared['op']['contact'],'f'*64)
  self.assertEqual(self.adapter.tick(),0);self.assertEqual(len(self.prepared),1);self.assertEqual(self.reads,1)
  self.assertFalse(any('INSERT INTO nexus_family_pilot_events' in s for s in self.sql))
 def test_generic_consent_never_join_and_source_foreign_denied(self):
  self.contacts['a'*64]=('MAE',True);self.events['b'*64]=('c'*64,self.now)
  with self.assertRaises(PermissionError):self.adapter.record_action(Cursor(self),clinic='clinic',contact='a'*64,event='b'*64,action=m.JOIN)
  with self.assertRaises(PermissionError):self.adapter.record_action(Cursor(self),clinic='clinic',contact='a'*64,event='b'*64,action='ACEITO')
  self.assertFalse(self.entries)
 def test_join_replay_and_leave_never_reenroll(self):
  c='a'*64;self.join(c);first=deepcopy(self.entries[c]);self.join(c)
  self.assertEqual(self.entries[c],first)
  self.events['b'*64]=(c,self.now)
  self.adapter.record_action(Cursor(self),clinic='clinic',contact=c,event='b'*64,action=m.LEAVE)
  self.join(c);self.assertEqual(self.entries[c]['state'],'left');self.vacancy();self.assertEqual(self.adapter.tick(),0)
 def test_existing_booking_and_uncertain_create_ineligible(self):
  c='a'*64;self.busy.add(c)
  with self.assertRaises(PermissionError):self.join(c)
  self.assertFalse(self.entries)
  self.busy.clear();self.join(c);self.busy.add(c);self.vacancy();self.assertEqual(self.adapter.tick(),0)
  self.assertEqual(self.entries[c]['state'],'invalidated')
 def test_no_fresh_evidence_no_preparation(self):
  self.join('a'*64);self.vacancy();self.fail_read=True
  with self.assertRaises(TimeoutError):self.adapter.tick()
  self.assertFalse(self.prepared);self.assertEqual(self.vacancies['op']['state'],'pending')
 def test_read_id_and_timestamp_mismatch_denied(self):
  self.join('a'*64);self.vacancy()
  self.provider.read_id='foreign'
  with self.assertRaises(PermissionError):self.adapter.tick()
  self.assertFalse(self.prepared)
 def test_unavailable_slot_no_any_fallback(self):
  self.join('a'*64);self.vacancy();self.options_enabled=False
  self.assertEqual(self.adapter.tick(),0);self.assertFalse(self.prepared)
 def test_prepared_revocation_and_expiry_no_next_candidate(self):
  self.join('a'*64);self.join('b'*64);self.vacancy();self.adapter.tick()
  self.contacts['a'*64]=('MAE',False)
  self.assertEqual(self.adapter.tick(),0);self.assertEqual(self.prepared['op']['state'],'invalidated')
  self.assertEqual(self.entries['b'*64]['state'],'active')
 def test_expired_unknown_do_not_reopen_or_cascade(self):
  self.join('a'*64);self.join('b'*64);self.vacancy();self.adapter.tick()
  self.prepared['op']['state']='unknown';self.now+=timedelta(minutes=6)
  self.assertEqual(self.adapter.tick(),0);self.assertEqual(self.prepared['op']['state'],'unknown')
  self.assertEqual(self.entries['b'*64]['state'],'active')
 def test_lost_commit_ack_then_restart_no_duplicate(self):
  self.join('a'*64);self.vacancy();self.fail_ack=True
  with self.assertRaises(TimeoutError):self.adapter.tick()
  self.assertEqual(len(self.prepared),1);self.assertEqual(self.adapter.tick(),0)
 def test_postwrite_time_crossing_expiry_rolls_back(self):
  self.join('a'*64);self.vacancy();self.after_insert=lambda:setattr(self,'now',self.now+timedelta(minutes=6))
  with self.assertRaises(PermissionError):self.adapter.tick()
  self.assertFalse(self.prepared);self.assertEqual(self.entries['a'*64]['state'],'active')
 def test_wrong_run_closed_config_and_pause_no_preparation(self):
  self.join('a'*64);self.vacancy();self.run='other'
  with self.assertRaises(PermissionError):self.adapter.tick()
  self.run='run';self.now=self.closes
  with self.assertRaises(PermissionError):self.adapter.tick()
  self.active=False;self.assertEqual(self.adapter.tick(),0)
 def test_expired_unattempted_vacancy_closes_without_blocking_distinct_release(self):
  self.join('a'*64);self.vacancy('old');self.now+=timedelta(minutes=21);self.vacancy('new')
  self.assertEqual(self.adapter.tick(),1);self.assertEqual(self.vacancies['old']['state'],'closed')
  self.assertNotIn('old',self.prepared);self.assertIn('new',self.prepared)
 def test_stop_revokes_preparation_without_reply_requeue(self):
  c='a'*64;self.join(c);self.vacancy();self.adapter.tick();self.contacts[c]=('MAE',False);self.events['e'*64]=(c,self.now)
  self.adapter.record_action(Cursor(self),clinic='clinic',contact=c,event='e'*64,action='PARAR')
  self.assertEqual(self.entries[c]['state'],'left');self.assertEqual(self.prepared['op']['state'],'invalidated')

class Provider:
 def __init__(self,f):self.f=f;self._current_read_authority=Authority();self.read_id=None
 def _config(self,cur,clinic):return self.f.configuration
 def connect(self):return self.f.connect()
 @contextmanager
 def __call__(self,clinic,contact):yield Scope(self.f,contact,self)

class Authority:
 _binding=()
 def __call__(self,*args):return True

class Scope:
 def __init__(self,f,contact,provider):self.f=f;self.contact=contact;self.provider=provider
 def begin(self,cur):pass
 def _load(self,cur,for_offer):return self.f.config,'a'*64,self.provider.read_id or self.f.evidence,self.f.started,None,self.f.now
 def options(self,cur):
  f=self.f
  if not f.options_enabled:return ()
  shape=next(v['shape']for v in f.vacancies.values()if v['state']=='pending');start,end=shape[-2:]
  i=WriteIntent('clinic','calendar','professional','unit','new-booking','new-operation','create',start,end)
  return (('fixture',BookingBinding(i,'slot',self.contact,'0'*64,'0'*64,'revision','evidence')),)

# READ authority and provider scope above are explicit test doubles only.

class IngestAndReleaseTests(unittest.TestCase):
 def test_signed_ingest_boundary_records_exact_action_after_event_and_dedup(self):
  import test_family_pilot_calendar_gate as gate
  g=gate.CalendarGateTests();g.setUp();self.addCleanup(g.doCleanups)
  calls=[]
  def record(cur,**kw):
   self.assertIn((g.clinic,kw['event']),cur.event_rows)
   self.assertEqual(kw['contact'],g.contact);calls.append(kw['action'])
  adapter=NS(record_action=record)
  raw=g.raw(m.JOIN)
  result=g.ingest(raw,waitlist_adapter=adapter);self.assertEqual(calls,[m.JOIN])
  self.assertNotIn('reserva confirmada',result['reply'].lower());self.assertFalse(g.cur.bookings)
  g.ingest(raw,waitlist_adapter=adapter);self.assertEqual(calls,[m.JOIN])
  g.ingest(g.raw('ACEITO'),waitlist_adapter=adapter);self.assertEqual(calls,[m.JOIN])
  g.cur.calendar_scope=False  # PARAR intentionally has no Calendar scope; clear sticky fixture marker.
  execute=g.cur.execute
  def stop_sql(sql,args=()):
   if sql.startswith('UPDATE nexus_family_pilot_contacts'):
    self.assertIn('consent_confirmed=FALSE',sql);self.assertEqual(args,g.key)
    g.cur.calls.append((sql,args));return
   return execute(sql,args)
  g.cur.execute=stop_sql
  g.ingest(g.raw('PARAR'),waitlist_adapter=adapter);self.assertEqual(calls,[m.JOIN,'PARAR'])
 def test_doctor_stop_persists_original_revocation_without_waitlist_hook(self):
  import test_family_pilot_calendar_gate as gate
  g=gate.CalendarGateTests();g.setUp();self.addCleanup(g.doCleanups)
  execute=g.cur.execute;revoked=[];adapter=Mock()
  def doctor_sql(sql,args=()):
   if sql.startswith('SELECT role,consent_confirmed'):
    g.cur.result=[('MEDICO',True)];return
   if sql.startswith('UPDATE nexus_family_pilot_contacts'):
    self.assertIn('consent_confirmed=FALSE',sql);revoked.append(args);return
   return execute(sql,args)
  g.cur.execute=doctor_sql
  result=g.ingest(g.raw('PARAR'),waitlist_adapter=adapter)
  self.assertEqual(revoked,[g.key]);self.assertTrue(g.conn.committed)
  self.assertIsNone(result['reply']);adapter.record_action.assert_not_called()
 def test_default_off_does_not_create_waitlist_from_text(self):
  import test_family_pilot_calendar_gate as gate
  g=gate.CalendarGateTests();g.setUp();self.addCleanup(g.doCleanups)
  g.ingest(g.raw(m.JOIN));self.assertFalse(any('waitlist' in s for s,_ in g.cur.calls))
 def test_applied_cancel_hooks_first_and_after_reschedule_current_vacancy_only(self):
  import test_family_cancel_integration_pg as first
  import test_cancel_after_reschedule_v3 as after
  for mode in ('first','after'):
   with self.subTest(mode=mode):
    fixture=first.Tests() if mode=='first' else after.Tests();fixture.setUp();self.addCleanup(fixture.doCleanups)
    f=fixture if mode=='first' else fixture.f
    ledger=Tests();ledger.setUp();self.addCleanup(ledger.doCleanups)
    module=ledger.adapter
    class ReleaseCursor:
     def __init__(inner,cur):inner.cur=cur;inner.connection=cur.connection
     def execute(inner,sql,args=()):
      if sql.startswith('SELECT o.state,o.operation,o.fingerprint,e.revision'):
       o,e,b=f.op,f.applied,f.book
       inner.row=(o['state'],o['operation'],o['fingerprint'],e['revision'],e['source_booking_revision'],e['source_occupancy_digest'],e['result_occupancy_digest'],b['active'],b['pending'],b['revision'])
      else:
       c=Cursor(ledger);c.execute(sql,args);inner.row=c.fetchone()
     def fetchone(inner):return inner.row
    f.engine._waitlist_release=lambda cur,cmd:module.record_release(ReleaseCursor(cur),cmd)
    if mode=='first':
     _,plan,_=f.turn('CANCELAR');f.turn(plan['interactive']['action']['buttons'][0]['reply']['id'],'button_reply','c'*64)
    else:fixture.confirm()
    expected_start=f.book['starts'];self.assertEqual(f.run_cancel().state,'applied')
    self.assertEqual(len(ledger.vacancies),1);v=next(iter(ledger.vacancies.values()))
    self.assertEqual(v['shape'][-2],expected_start);self.assertEqual(v['revision'],1 if mode=='first' else 2)
    self.assertEqual(f.run_cancel().state,'reconciliation_required');self.assertEqual(len(ledger.vacancies),1)
 def test_unknown_cancel_never_records_vacancy(self):
  import test_family_cancel_integration_pg as first
  f=first.Tests();f.setUp();self.addCleanup(f.doCleanups);hook=Mock();f.engine._waitlist_release=hook
  _,plan,_=f.turn('CANCELAR');f.turn(plan['interactive']['action']['buttons'][0]['reply']['id'],'button_reply','c'*64)
  f.timeout=True;self.assertEqual(f.run_cancel().state,'reconciliation_required');hook.assert_not_called()

class HostWiringTests(unittest.TestCase):
 def test_default_off_and_explicit_fenced_worker_no_delivery(self):
  import test_family_operator_write_factory as wf
  from nexus_adaptacao.google_integration_runtime import GoogleIntegrationRuntime
  from nexus_adaptacao.family_supervised_host import create_operator_supervised_host
  from nexus_adaptacao.pilot_refresh_fence_pg import PostgresPilotRefreshFence
  from contextlib import nullcontext
  f=wf.Tests();f.setUp();self.addCleanup(f.doCleanups);p=f.f
  args=dict(google_runtime=GoogleIntegrationRuntime({},read_reader_factory=lambda _:None),provider=p.provider,
   authority=p.authority,snapshot_reader=p.snapshot,policies=f.policies,vault=f.vault,
   transport_factory=f.factory._transport,clock=lambda:p.f.now,capacity=1,enabled=True)
  host=create_operator_supervised_host(**args);self.addCleanup(host.stop);self.assertIsNone(host._waitlist)
  with self.assertRaises(ValueError):create_operator_supervised_host(**args,waitlist_enabled=True)
  gate=PostgresPilotRefreshFence(connect=lambda:None,group_id=b'g'*32,clinic_id='clinic',run_id='run',principal='nexus_pilot_runtime_v1',enabled=True)
  gate.operation=Mock(side_effect=lambda **kw:nullcontext())
  host=create_operator_supervised_host(**args,waitlist_enabled=True,cancel_enabled=True,run_window_required=True,admission=gate);self.addCleanup(host.stop)
  self.assertIs(host._worker._composition._waitlist,host._waitlist)
  self.assertEqual(host._worker._composition._cancel._waitlist_release,host._waitlist.record_release)
  with patch.object(host._waitlist,'tick',return_value=1) as tick:
   host._prepare_waitlist();tick.assert_not_called();host._active.set();host._ready.set()
   host._prepare_waitlist();host._prepare_waitlist();tick.assert_called_once();gate.operation.assert_called_once_with(kind='worker')
   gate.operation.side_effect=PermissionError('fenced');host._next_waitlist=0
   with self.assertLogs('nexus.meta.family',level='WARNING'):host._prepare_waitlist()
   tick.assert_called_once()

class BusySQLPredicateTests(unittest.TestCase):
 def test_real_create_states_execute_actual_predicate(self):
  # SQLite only executes this portable SELECT/LEFT JOIN predicate. This is NOT
  # PostgreSQL/transaction/concurrency validation and does not replace that gate.
  import sqlite3
  db=sqlite3.connect(':memory:');self.addCleanup(db.close)
  db.execute("ATTACH DATABASE ':memory:' AS morpheus_changes_v1")
  db.execute('CREATE TABLE nexus_family_calendar_writes(clinic_id,contact_digest,booking_id,state)')
  db.execute('CREATE TABLE morpheus_changes_v1.bookings(clinic,booking,active,pending)')
  class ExecutingCursor:
   def execute(self,sql,args):self.result=db.execute(sql.replace('%s','?'),args)
   def fetchone(self):return self.result.fetchone()
  subject=NS(clinic='clinic');cur=ExecutingCursor()
  cases=[('staged',None,True),('attempted',None,True),('unknown',None,True),
         ('applied',None,True),('applied',(False,None),False),
         ('applied',(True,None),True),('applied',(False,'operation'),True)]
  for state,booking,busy in cases:
   with self.subTest(state=state,booking=booking):
    db.execute('DELETE FROM nexus_family_calendar_writes');db.execute('DELETE FROM morpheus_changes_v1.bookings')
    db.execute('INSERT INTO nexus_family_calendar_writes VALUES(?,?,?,?)',('clinic','patient','booking',state))
    if booking is not None:db.execute('INSERT INTO morpheus_changes_v1.bookings VALUES(?,?,?,?)',('clinic','booking',*booking))
    self.assertIs(m.FamilyWaitlistPG._busy(subject,cur,'patient'),busy)
    self.assertFalse(m.FamilyWaitlistPG._busy(subject,cur,'other-patient'))
    self.assertFalse(m.FamilyWaitlistPG._busy(NS(clinic='other-clinic'),cur,'patient'))

if __name__=='__main__':unittest.main()
