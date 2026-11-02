import copy,sys,types,unittest
from datetime import timedelta
from unittest.mock import patch
import closed_successor as c
from test_closed_stage import fixture
class Tests(unittest.TestCase):
 def grant(self,mutate=None):
  p,n=fixture();g=dict(action='SUCCEED_CLOSED_ONLY',packet=p,component_sha256=c.implementation_digest(),render_owner='fixture',worker_service='fixture-worker',web_service='fixture-web');row=[g,'operator',n+timedelta(seconds=60),False]
  if mutate:mutate(row)
  class Cur:
   def __init__(self):self.rows=iter([tuple(row),None,(n,)])
   def execute(self,*a):pass
   def fetchone(self):return next(self.rows)
  with patch.object(c,'owner_identity'):return c.read_grant(Cur(),'8'*64)
 def test_exact_fresh_authority(self):self.assertEqual(self.grant()[0]['action'],'SUCCEED_CLOSED_ONLY')
 def test_revoked_authority_denied(self):
  with self.assertRaises(PermissionError):self.grant(lambda r:r.__setitem__(3,True))
 def test_expired_authority_denied(self):
  with self.assertRaises(PermissionError):self.grant(lambda r:r.__setitem__(2,r[2]-timedelta(minutes=3)))
 def test_code_mismatch_denied(self):
  with self.assertRaises(PermissionError):self.grant(lambda r:r[0].__setitem__('component_sha256','0'*64))
 def test_wrong_actor_denied(self):
  with self.assertRaises(PermissionError):self.grant(lambda r:r.__setitem__(1,'other'))
 def test_new_id_reuse_denied(self):
  with self.assertRaises(PermissionError):self.grant(lambda r:r[0]['packet']['finite'].__setitem__('custodian_nonce','8'*64))
 def test_concrete_bridge_type_required(self):
  class Bridge:pass
  with patch.dict(sys.modules,{'authenticated_bridge':types.SimpleNamespace(AuthenticatedBridge=Bridge)}):
   with self.assertRaises(PermissionError):c.observe_backend(object(),{})
 def test_backend_live_worker_rejected(self):
  class Bridge:
   def fetch_service(self,service):
    from datetime import datetime,timezone
    return dict(account_id='fixture',service={'id':service,'suspended':'not_suspended'},fetched_at=datetime.now(timezone.utc))
  with patch.dict(sys.modules,{'authenticated_bridge':types.SimpleNamespace(AuthenticatedBridge=Bridge)}):
   with self.assertRaises(PermissionError):c.observe_backend(Bridge(),dict(worker_service='worker',web_service='web',render_owner='fixture'))
 def test_runtime_acl_any_privilege_denied(self):
  class Cur:
   def execute(self,*a):pass
   def fetchone(self):return (True,True,False)
  with patch.object(c.s.f,'identity'):
   with self.assertRaises(PermissionError):c.owner_identity(Cur())
 def test_execution_defaults_off_without_dependency_access(self):
  calls=[]
  with self.assertRaises(PermissionError):c.apply_once(connect=lambda:calls.append('connected'),env={},wiring=None,bridge=None,authority_id='8'*64)
  self.assertEqual(calls,[])
 def test_backend_protocol_and_disabled_supervisor(self):
  from datetime import datetime,timezone
  g=self.grant()[0];g['packet']['external_evidence']='1'*64
  class Bridge:
   protocol=1;enabled=False;archive_ok=True
   def fetch_service(self,service):return dict(account_id='fixture',service={'id':service,'suspended':'suspended'},fetched_at=datetime.now(timezone.utc))
   def fetch_runtime_state(self,service):return dict(protocol_version=self.protocol,service_id=service,code_sha=c.s.CODE,supervisor_running=False,supervisor_enabled=self.enabled,refresh_enabled=False,cancel_enabled=False,reschedule_enabled=False,observed_at=datetime.now(timezone.utc))
   def read_verified_archive(self,ref):return dict(sha256=ref,kind='CLOSED_SUCCESSOR_PREIMAGE',group=g['packet']['old_fence']['group_id'],run=g['packet']['old_run'],bundle_sha256=c.s.f.sha(c.s.archive_bundle(g['packet'])) if self.archive_ok else '0'*64)
  with patch.dict(sys.modules,{'authenticated_bridge':types.SimpleNamespace(AuthenticatedBridge=Bridge)}):
   self.assertEqual(len(c.observe_backend(Bridge(),g)),64)
   for name,value in [('protocol',2),('enabled',True),('archive_ok',False)]:
    b=Bridge();setattr(b,name,value)
    with self.assertRaises(PermissionError):c.observe_backend(b,g)
 def test_no_broad_data_table_barrier(self):
  from pathlib import Path
  source=Path(c.__file__).read_text()
  self.assertNotIn('LOCK TABLE nexus_oauth_v1.tokens',source)
  self.assertIn('lock_historical_scope(cur,wiring,packet,authority_id)',source)
if __name__=='__main__':unittest.main()
