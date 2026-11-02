"""Bounded concrete bridge checks with trusted-transport doubles, no DB/network."""
import unittest
from datetime import datetime,timedelta,timezone
from unittest.mock import patch
from concrete_custody import ConcreteCustody,stable,implementation_digest

class Backend:
 def __init__(self,now):self.now=now;self.worker='suspended';self.supervisor=False;self.stale=False;self.wrong=False;self.calls=[]
 def fetch_service(self,service):
  self.calls.append(service)
  return dict(service={'id':service,'suspended':self.worker if service=='worker-fixture' else 'not_suspended'},fetched_at=self.now-timedelta(seconds=31 if self.stale else 0),account_id='owner-fixture',source='authenticated_render_connector')
 def fetch_runtime_state(self,service):
  from quarantine_plan import CODE
  return dict(source='authenticated_existing_backend',service_id=service,code_sha='wrong' if self.wrong else CODE,protocol_version=1,supervisor_enabled=False,supervisor_running=self.supervisor,refresh_enabled=False,cancel_enabled=False,reschedule_enabled=False,fence_state='UNKNOWN',create_enabled=False,observed_at=self.now)
class Tests(unittest.TestCase):
 def setUp(self):
  self.now=datetime(2026,11,2,21,40,tzinfo=timezone.utc)
  # Only isolated validation methods: bypassing init here is NOT production wiring.
  self.c=object.__new__(ConcreteCustody);self.c.render=Backend(self.now);self.c.clock=lambda:self.now
  self.g={'worker_service':'worker-fixture','web_service':'web-fixture','render_owner':'owner-fixture','clinic':'fixture-clinic','run':'fixture-run'}
  self.patch=patch('socket.socket',side_effect=AssertionError('network forbidden'));self.patch.start();self.addCleanup(self.patch.stop)
 def test_worker_suspended_web_gated_does_not_require_web_shutdown(self):
  h=self.c._external(self.g);self.assertEqual(len(h),64);self.assertEqual(self.c.render.calls,['worker-fixture','web-fixture'])
 def test_wrong_or_stale_or_running_state_denied(self):
  for key,value in [('worker','not_suspended'),('supervisor',True),('stale',True),('wrong',True)]:
   self.c.render=Backend(self.now);setattr(self.c.render,key,value)
   with self.assertRaises(ValueError):self.c._external(self.g)
 def test_id_reuse_rejected_by_authority_guard_before_consumption(self):
  from concrete_custody import require_distinct_close_id
  grant={'owner':'a'*64,'custodian':'b'*64,'old_claim':'c'*64}
  for old in grant.values():
   with self.assertRaises(ValueError):require_distinct_close_id(old,grant)
  require_distinct_close_id('d'*64,grant)
 def test_canonical_preimage_not_process_specific_memoryview_repr(self):
  self.assertEqual(stable((memoryview(b'abc'),self.now)),stable((b'abc',self.now)))
  self.assertEqual(len(implementation_digest()),64)

class TemporalBoundaryTests(unittest.TestCase):
 def test_expired_old_profile_with_fresh_close_and_expired_close(self):
  import sys
  from pathlib import Path
  import os
  root=Path(os.environ.get('NEXUS_QUARANTINE_SOURCE_ROOT',str(Path(__file__).resolve().parents[2])))
  with patch.object(sys,'path',[str(root/'private_maintenance'),str(root/'private_maintenance/supplied'),str(root/'nexus_integrado')]+sys.path):
   from historical_snapshot import historical_profile
   from concrete_custody import require_current_close
   now=datetime(2026,11,2,23,0,tzinfo=timezone.utc);old_end=now-timedelta(hours=2)
   a=[None]*22
   for k,v in {0:'fixture',4:old_end-timedelta(hours=2),7:old_end,21:old_end+timedelta(seconds=90),11:'fixture-source',12:3,13:'a'*64,15:'b'*64}.items():a[k]=v
   profile=historical_profile(a)
   self.assertLess(profile.execution_until,now)
   require_current_close(now,now+timedelta(seconds=30))
   with self.assertRaises(ValueError):require_current_close(now,now)
 def test_close_expiring_during_precommit_cannot_commit(self):
  from test_quarantine_plan import Test as Fixture
  from dataclasses import replace
  f=Fixture();f.setUp();o=f.o;c=object.__new__(ConcreteCustody)
  c.grant=({},'fixture-actor',f.now+timedelta(seconds=1));c.before={'fence':'before'};c.evidence={}
  class Cur:
   def __init__(self):self.rows=[]
   def execute(self,sql,args=()):
    self.rows=[(f.now+timedelta(seconds=2),)] if sql=='SELECT clock_timestamp()' else [(o.fence.group,o.fence.clinic,o.fence.run,o.fence.generation,o.fence.owner,o.fence.custodian,'INDETERMINATE_NOT_REPLAYED',False,{})]
   def fetchone(self):return self.rows.pop(0) if self.rows else None
  with patch.object(c,'_grant',return_value=c.grant),patch.object(c,'_external',return_value='hash'),patch.object(c,'_capture',return_value=(replace(o.fence,state='CLOSED'),None,o.execution_claim,{'fence':'closed'},f.now)):
   with self.assertRaises(ValueError):c.verify_precommit(Cur(),o,'e'*64)

if __name__=='__main__':unittest.main(verbosity=2)
