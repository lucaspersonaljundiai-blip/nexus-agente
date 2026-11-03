"""Regression: fixed allowlisted stages survive the actual finite loop and worker."""
import ast, contextlib, importlib.util, io, json, secrets, sys, threading, types, unittest
from datetime import datetime,timedelta,timezone
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parent.parent
BASE=ROOT/'private_maintenance'
OUT=BASE
sys.path[:0]=[str(BASE),str(BASE/'supplied'),str(ROOT/'nexus_integrado')]
from finite_refresh import FiniteRefreshApproval
from maintenance import Credential

def finite(path,stage,details=None):
 import fenced_maintenance as real
 calls=[]; now=datetime(2026,11,2,20,10,tzinfo=timezone.utc); end=now+timedelta(hours=2,minutes=5)
 nonce='a'*64
 def approval(owner):
  return FiniteRefreshApproval('fixture',b'r'*32,'fixture-run',owner,nonce,b'p'*32,b'r'*32,b'w'*32,now-timedelta(minutes=1),end,end,end-timedelta(hours=2),True,True)
 def once(**kwargs):
  calls.append('one_attempt')
  return {'status':'RECONCILIATION_REQUIRED_NO_RETRY','stage':stage,'secret':'MUST_NOT_ESCAPE',**(details or {})}
 class Gate:
  def snapshot(self):
   calls.append('snapshot')
   return dict(group_id=b'r'*32,run_id='fixture-run',closes_at=end,opens_at=end-timedelta(hours=2),database_now=now,authority_until=end,state='RUNNING',custodian_nonce=None)
  def attest_ready(self,*args):raise AssertionError('Must not resume or heartbeat')
 with patch.object(real,'run_once',side_effect=once):
  result=real.run_finite(gate=Gate(),approval_factory=approval,ports_factory=lambda:None,live_check=lambda:None,verify_current=lambda:None,inspect_credentials=lambda a:{k:Credential((k,),now-timedelta(seconds=1),True) for k in ('read','write')},custodian_nonce=nonce,deadline=end,clock=lambda:now,sleep=lambda _:calls.append('sleep'),enabled=True)
 return result,calls

def worker(result):
 cli=types.ModuleType('custodian_cli');cli.load_manifest=lambda p:{};cli.exclusive_process=lambda p:contextlib.nullcontext();cli.execute=lambda *a,**kw:result
 with patch.dict(sys.modules,{'custodian_cli':cli}):
  spec=importlib.util.spec_from_file_location('fixture_worker',OUT/'custodian_worker.py');m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
 with patch.object(m.signal,'signal',return_value=None),patch.object(m,'park',side_effect=m.WorkerTermination),contextlib.redirect_stdout(io.StringIO()) as out:m.main(['--manifest','fixture','--run'])
 return out.getvalue()

class Test(unittest.TestCase):
 def test_safe_inner_stage_survives_finite_loop_and_worker(self):
  for stage in ('renew_read','renew_write','verify_both','restore_create_cas','fenced_private_attempt'):
   with self.subTest(stage=stage):
    fixed,calls=finite(OUT/'fenced_maintenance.py',stage)
    self.assertEqual(fixed['stage'],stage)
    self.assertEqual(calls,['snapshot','one_attempt'])
    output=worker(fixed);self.assertIn('"phase": "'+stage+'"',output);self.assertNotIn('MUST_NOT_ESCAPE',output)
  for stage in ('MUST_NOT_ESCAPE',{'secret':'MUST_NOT_ESCAPE'},None):
   fixed,calls=finite(OUT/'fenced_maintenance.py',stage)
   self.assertEqual(fixed['stage'],'refresh_cycle');self.assertNotIn('MUST_NOT_ESCAPE',worker(fixed))
if __name__=='__main__':unittest.main(verbosity=2)
