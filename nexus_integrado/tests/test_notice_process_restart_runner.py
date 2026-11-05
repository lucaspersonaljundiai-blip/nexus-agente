"""Offline restart-runner boundaries; no PostgreSQL, child execution or providers."""
from contextlib import contextmanager
from copy import deepcopy
import json
from pathlib import Path
import signal
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch, Mock

SCRIPTS=Path(__file__).resolve().parents[2]/'scripts/local_db'
sys.path.insert(0,str(SCRIPTS))
import validate_calendar_local as calendar
import validate_notice_process_restart_local as restart
import synthetic_calendar_authority as authority

DATABASE='nexus_rehearsal_'+'d'*32
PRIVATE='postgresql://nexus_pilot_runtime_v1:synthetic@127.0.0.1:5432/nexus_pilot_local?sslmode=require&require_auth=scram-sha-256'
DSN=PRIVATE.replace('/nexus_pilot_local?','/'+DATABASE+'?')


def checkpoint():
 raw={'object':'whatsapp_business_account','entry':[{'changes':[{'field':'messages','value':{
  'messaging_product':'whatsapp','metadata':{'phone_number_id':calendar.PHONE},
  'messages':[{'from':calendar.PATIENT,'id':'wamid.synthetic.calendar.in.7','type':'interactive',
   'interactive':{'type':'button_reply','button_reply':{'id':'NXS1.'+'a'*64}}}]}}]}]}
 checks=dict.fromkeys(('authority_binding_rls_not_caller_clinic_setting','runtime_cannot_mutate_authority',
  'fresh_process_local_host_and_empty_handoff','authenticated_start_csrf_and_session_real_pg',
  'webhook_unavailable_before_start','fictional_briefing_collected_before_offer',
  'google_read_to_persisted_offer','selection_refresh_without_booking'),True)
 payload={'messaging_product':'whatsapp','recipient_type':'individual','to':calendar.PATIENT,
  'type':'text','text':{'body':'Agendamento de teste confirmado na agenda. Nenhuma consulta clinica real.'}}
 return dict(version=1,pid=40001,confirm=json.dumps(raw),
  event=dict(id='synthetic',summary='NEXUS - TESTE FICTICIO',status='confirmed',etag='"synthetic-v1"',
   transparency='opaque',start={'dateTime':'2026-11-06T12:00:00+00:00'},
   end={'dateTime':'2026-11-06T12:30:00+00:00'},extendedProperties={'private':{'nexusOwner':'synthetic'}}),
  calls=['READ','READ','GET','POST'],sends=[[payload,'wamid.synthetic.calendar.0']],checks=checks,ack_observed=True)


class CheckpointTests(unittest.TestCase):
 def test_valid_fictional_checkpoint_survives_json_roundtrip(self):
  value=checkpoint()
  self.assertEqual(calendar.validate_process_checkpoint(json.loads(json.dumps(value))),value)

 def test_missing_ack_foreign_recipient_extra_credentials_and_duplicate_create_fail(self):
  good=checkpoint();bad=[]
  for updates in ({'ack_observed':False},{'pid':True},{'dsn':PRIVATE},{'version':True}):
   bad.append(good|updates)
  value=deepcopy(good);value['calls'].append('POST');bad.append(value)
  value=deepcopy(good);value['sends'][0][0]['to']=calendar.PROFESSIONAL;bad.append(value)
  value=deepcopy(good);value['event']['access_token']='fictional-but-forbidden';bad.append(value)
  value=deepcopy(good);value['checks']['renewed_ttl']=True;bad.append(value)
  value=deepcopy(good);value['sends'][0][0]['text']['body']='No confirmation';bad.append(value)
  for value in bad:
   with self.subTest(keys=list(value)),self.assertRaises(ValueError):calendar.validate_process_checkpoint(value)

 def test_checkpoint_mode_guard_precedes_database_writes(self):
  options=[{'process_checkpoint':object(),'notice_recovery':True},
   {'process_checkpoint':lambda _:None}, {'resume_checkpoint':checkpoint()},
   {'notice_recovery':True,'process_checkpoint':lambda _:None,'resume_checkpoint':checkpoint()}]
  for extra in options:
   with patch.object(calendar,'maintenance') as io,patch.object(calendar,'install_professional_structure') as install:
    with self.assertRaises(ValueError):
     calendar.journey(DSN,DATABASE,None,None,[],None,None,None,
      professional_notice=True,supervised=True,**extra)
    io.assert_not_called();install.assert_not_called()

 def test_material_must_be_fixed_synthetic_before_connection(self):
  with patch.object(authority.psycopg,'connect') as connect:
   for material in ({},{'environ':{'HTTP_COOKIE':'real'},'binding':[]}):
    with self.assertRaises(ValueError):authority.mount_synthetic_authority(DSN,DATABASE,material)
   connect.assert_not_called()

 def test_ipc_errors_timeout_incomplete_evidence_and_size_are_rejected(self):
  pipe=Mock();pipe.poll.return_value=False
  with self.assertRaises(RuntimeError):restart._receive(pipe,'checkpoint')
  pipe.recv_bytes.assert_not_called();pipe.poll.return_value=True
  for message in ({'kind':'error','error_type':'RuntimeError'},
                  {'kind':'checkpoint','data':checkpoint(),'dsn':PRIVATE},
                  {'kind':'result','pid':40002,'checks':{}}):
   pipe.recv_bytes.return_value=json.dumps(message).encode()
   with self.assertRaises(RuntimeError):restart._receive(pipe,message.get('kind') if message.get('kind')=='result' else 'checkpoint')
  with self.assertRaises(ValueError):restart._send(pipe,{'oversized':'x'*(restart.MAX_MESSAGE+1)})
  pipe.send_bytes.assert_not_called()


class OrchestrationTests(unittest.TestCase):
 def fixture(self):
  events=[];children=[]
  class Child:
   def __init__(self,**kwargs):
    self.kwargs=kwargs;self.pid=None;self.exitcode=None;self.alive=False
    children.append(self)
   def start(self):self.pid=40000+len(children);self.alive=True;events.append(('start',self.pid))
   def is_alive(self):return self.alive
   def terminate(self):self.alive=False;self.exitcode=-signal.SIGTERM;events.append(('terminate',self.pid))
   def join(self,timeout=None):
    if timeout is not None:self.alive=False;self.exitcode=0
    events.append(('join',self.pid))
  ctx=SimpleNamespace(get_start_method=lambda:'spawn',Process=Child,
   Pipe=lambda **kwargs:(Mock(),Mock()))
  @contextmanager
  def database(private):
   self.assertEqual(private,PRIVATE);events.append('database_created')
   try:yield DSN,DATABASE
   finally:
    self.assertTrue(all(not child.is_alive() and ('join',child.pid) in events for child in children))
    events.append('database_dropped')
  @contextmanager
  def prepared(dsn,database,**kwargs):
   self.assertEqual((dsn,database),(DSN,DATABASE));self.assertEqual(kwargs,{'changes':True})
   yield {'synthetic_material':'only'}
  cp=checkpoint()
  checks=dict.fromkeys(restart.RESTART_CHECKS|restart.validate_checks.__globals__['REQUIRED_CHECKS'],True)
  result=dict(kind='result',pid=40002,checks=checks)
  return ctx,events,children,database,prepared,cp,result

 def test_two_fresh_children_join_before_parent_cleanup_and_sanitized_result(self):
  ctx,events,children,db,prepared,cp,result=self.fixture()
  def maintenance(sql):
   self.assertEqual(events[-1],'database_dropped');self.assertIn(DATABASE,sql);return '0'
  with patch.object(restart,'ephemeral_database',db),patch.object(restart,'prepared_synthetic_authority',prepared),\
       patch.object(restart,'_receive',side_effect=[cp,result]),\
       patch.object(restart,'_durable_snapshot',return_value=('same-operation','same-run')) as proof,\
       patch.object(restart,'maintenance',side_effect=maintenance):
   report=restart.run_restart(PRIVATE,context=ctx)
  self.assertEqual(len(children),2)
  self.assertEqual([c.kwargs['target'] for c in children],[restart._child,restart._child])
  self.assertEqual(children[0].kwargs['args'][0],DSN)  # private spawn IPC, not argv or JSON
  self.assertIsNone(children[0].kwargs['args'][-1]);self.assertEqual(children[1].kwargs['args'][-1],cp)
  self.assertEqual([c.kwargs['notice_count'] for c in proof.call_args_list],[0,0,1])
  self.assertLess(events.index(('join',40001)),events.index(('start',40002)))
  serialized=json.dumps(report)
  self.assertNotIn(PRIVATE,serialized);self.assertNotIn(DSN,serialized)
  self.assertTrue(report['exclusive_database_removed'])
  self.assertEqual(report['professional_before_termination']['state'],'REQUIRES_RECONCILIATION')
  self.assertEqual(report['professional_after_recovery']['state'],'PROVIDER_ACCEPTED_WITH_DURABLE_REF')

 def test_timeout_terminates_only_owned_child_and_joins_before_cleanup(self):
  ctx,events,children,db,prepared,cp,result=self.fixture()
  with patch.object(restart,'ephemeral_database',db),patch.object(restart,'prepared_synthetic_authority',prepared),\
       patch.object(restart,'_receive',side_effect=RuntimeError('timeout')),\
       patch.object(restart,'maintenance') as maintenance:
   with self.assertRaises(RuntimeError):restart.run_restart(PRIVATE,context=ctx)
  self.assertEqual(len(children),1);self.assertIn(('terminate',40001),events)
  self.assertEqual(events[-1],'database_dropped');maintenance.assert_not_called()

 def test_changed_durable_state_fails_before_second_child(self):
  ctx,events,children,db,prepared,cp,result=self.fixture()
  with patch.object(restart,'ephemeral_database',db),patch.object(restart,'prepared_synthetic_authority',prepared),\
       patch.object(restart,'_receive',return_value=cp),\
       patch.object(restart,'_durable_snapshot',side_effect=[('original',),('changed',)]):
   with self.assertRaises(RuntimeError):restart.run_restart(PRIVATE,context=ctx)
  self.assertEqual(len(children),1);self.assertEqual(events[-1],'database_dropped')

 def test_bad_dsn_or_inherited_fork_context_fails_before_database(self):
  with patch.object(restart,'ephemeral_database') as db:
   with self.assertRaises(ValueError):restart.run_restart(PRIVATE.replace('127.0.0.1','remote.invalid'))
   with self.assertRaises(ValueError):restart.run_restart(PRIVATE,context=SimpleNamespace(get_start_method=lambda:'fork'))
   db.assert_not_called()


if __name__=='__main__':unittest.main()
