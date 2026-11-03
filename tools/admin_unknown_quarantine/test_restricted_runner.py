"""Sequencing model only: real runner/ledger, simulated materializer/apply/DB.
Not the requested full isolated composition proof. No sockets.
"""
import unittest,socket
from unittest.mock import patch
import test_create_off_compat as compat
from test_pipeline import ModelDB,ModelConnection
from pipeline_ledger import PipelineLedger,digest
import restricted_recovery_runner as r

class Tests(unittest.TestCase):
 def make(self):
  p,_=compat.MaterializerBoundary().plan();db=ModelDB(p)
  db.events=[('close',0,'INTENT','a'*64,'RECOVER_AND_START_DISTINCT_CONTEXT',p['step_digests']['close']),('close',0,'ACK','a'*64,'RECOVER_AND_START_DISTINCT_CONTEXT',digest(dict(status='CLOSED_QUARANTINED_NOT_OPERATIONAL',stage='closed_quarantined',operational=False,retry_allowed=False)))]
  ledger=PipelineLedger(connect=db.connect,owner='owner',runtime_role='runtime',pipeline_id='a'*64,plan=p,implementation_sha256='c'*64,execute=True)
  return p,db,ledger
 def exercise(self,fail=None):
  p,db,ledger=self.make();calls=[]
  def materialize(**kw):
   calls.append('materializer')
   if fail=='materializer':raise ConnectionError('uncertain materializer commit')
   if fail=='ledger_ack':db.fail_ack=True
   return dict(status='CHILD_AUTHORITY_CREATED',authority_id=p['successor_id'],purpose='SUCCEED_CLOSED_ONLY',payload_sha256='f'*64)
  def apply(**kw):
   calls.append('apply_once')
   return dict(status='HELD_UNCERTAIN_NO_RETRY',phase='commit',ready=False) if fail=='apply' else dict(r.SUCCESS)
  with patch.object(socket,'socket',side_effect=AssertionError('No network')),patch.object(r.authorities,'parent'),patch.object(r.authorities,'acknowledged'),patch.object(r.authorities,'materialize_successor',side_effect=materialize),patch.object(r.closed_successor,'apply_once',side_effect=apply):
   result=r.run(ledger=ledger,env={},old_wiring=None,bridge=None,execute=True)
   if fail:
    first=list(calls);db.fail_ack=False
    replay=r.run(ledger=ledger,env={},old_wiring=None,bridge=None,execute=True)
    self.assertEqual(calls,first);self.assertEqual(replay['status'],'HELD_NO_RETRY')
  return result,calls,db
 def test_success_stops_at_staged_not_ready(self):
  out,calls,db=self.exercise();self.assertEqual(out,r.SUCCESS);self.assertEqual(calls,['materializer','apply_once']);self.assertEqual([e[0] for e in db.events if e[2]=='ACK'],['close','materialize_successor','successor'])
 def test_uncertain_each_boundary_no_forward_no_replay(self):
  for boundary in ('materializer','ledger_ack','apply'):
   with self.subTest(boundary=boundary):
    out,calls,db=self.exercise(boundary);self.assertEqual(out['status'],'HELD_NO_RETRY');self.assertEqual(calls,['materializer','apply_once'] if boundary=='apply' else ['materializer']);self.assertNotIn('successor',[e[0] for e in db.events if e[2]=='ACK'])
 def test_defaults_off(self):
  with self.assertRaises(PermissionError):r.run(ledger=None,env={},old_wiring=None,bridge=None)
if __name__=='__main__':unittest.main(verbosity=2)
