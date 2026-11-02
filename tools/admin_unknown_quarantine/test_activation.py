import copy,sys,types,unittest
from datetime import datetime,timedelta,timezone
from unittest.mock import patch
import activation as a
class Tests(unittest.TestCase):
 def fixture(self):
  now=datetime.now(timezone.utc)
  g=dict(action='ACTIVATE_SUCCESSOR_AND_START',component_sha256=a.implementation_digest(),successor_id='1'*64,successor_audit_sha256='2'*64,group='3'*64,run='prep-'+'4'*32,generation=3,custodian='5'*64,policy_preimage_sha256='6'*64,operations=dict(create=True,cancel=True,reschedule=True),render_owner='fixture',worker_service='worker',web_service='web')
  return g,now
 def grant(self,mutate=None):
  g,now=self.fixture();row=[g,'actor',now+timedelta(minutes=5),False]
  if mutate:mutate(row)
  class Cur:
   def __init__(self):self.rows=iter([tuple(row),None,(now,)])
   def execute(self,*args):pass
   def fetchone(self):return next(self.rows)
  with patch.object(a,'identity'):return a.grant(Cur(),'7'*64)
 def test_policy_and_start_default_off(self):
  for function in (a.activate_policies_once,a.start_supervisor_once):
   calls=[];kwargs=dict(connect=lambda:calls.append('connect'),new_wiring=None,bridge=None,authority_id='7'*64)
   if function is a.activate_policies_once:kwargs['env']={}
   else:kwargs['csrf_token']='fixture-only'
   with self.assertRaises(PermissionError):function(**kwargs)
   self.assertEqual(calls,[])
 def test_fresh_exact_authority(self):self.assertEqual(self.grant()[0]['action'],'ACTIVATE_SUCCESSOR_AND_START')
 def test_revoked_expired_code_mismatch_rejected(self):
  for mutate in (lambda r:r.__setitem__(3,True),lambda r:r.__setitem__(2,r[2]-timedelta(hours=1)),lambda r:r[0].__setitem__('component_sha256','0'*64)):
   with self.assertRaises(PermissionError):self.grant(mutate)
 def test_no_create_false_or_truthy_permission(self):
  for value in (False,1,'true'):
   with self.assertRaises(PermissionError):self.grant(lambda r:r[0]['operations'].__setitem__('create',value))
 def fence(self,ready=True,mutate=None,before_start=True,opens_offset=timedelta(minutes=1),closes_offset=timedelta(hours=2)):
  g,now=self.fixture();row=[3,'RUNNING',None,None,now+closes_offset,now+timedelta(seconds=20) if ready else None,g['custodian']]
  claim=['8'*64,now,False] if ready else [None,None,False]
  if mutate:mutate(row,claim)
  window=(now+opens_offset,row[4],g['run'])
  class Cur:
   def __init__(self):self.rows=iter([tuple(row),None,window,(now,),(True,),tuple(claim)])
   def execute(self,*args):pass
   def fetchone(self):return next(self.rows)
  w=types.SimpleNamespace(read_hash=bytes.fromhex(g['group']),reader=types.SimpleNamespace(fields={'clinic_id':'fixture'}))
  return a.validate_new_fence(Cur(),g,w,ready=ready,before_start=before_start)
 def test_readiness_must_be_actual_fresh_custodian_claim(self):
  self.fence()
  for mutate in (lambda r,c:r.__setitem__(5,None),lambda r,c:c.__setitem__(0,None),lambda r,c:r.__setitem__(1,'UNKNOWN'),lambda r,c:r.__setitem__(2,'f'*64)):
   with self.assertRaises(PermissionError):self.fence(mutate=mutate)
 def test_initial_activation_requires_unconsumed_new_claim(self):
  self.fence(ready=False)
  with self.assertRaises(PermissionError):self.fence(ready=False,mutate=lambda r,c:c.__setitem__(0,'8'*64))
 def test_legitimate_new_context_refresh_may_advance_generation(self):
  self.assertEqual(self.fence(mutate=lambda r,c:r.__setitem__(0,4))[0][0],4)
  with self.assertRaises(PermissionError):self.fence(mutate=lambda r,c:r.__setitem__(0,2))
 def start_case(self,readback_failure=False):
  g,now=self.fixture();ready=dict(authority=g,generation=3,claim_nonce='8'*64);calls=[]
  class Bridge:
   def start_supervisor(self,*,csrf_token,execute=False):
    calls.append('HTTP_START')
    if not readback_failure:raise TimeoutError('ACK lost')
    return {'supervisor_active':True}
  used=False
  def consume(*args):
   nonlocal used
   if used:raise PermissionError('attempt consumed')
   used=True;calls.append('DURABLE_ATTEMPT');return(g,'actor',now+timedelta(minutes=5))
  def verify(**kwargs):
   if kwargs.get('supervisor_running'):raise PermissionError('readback mismatch')
   return ready
  with patch.object(a,'verify_ready_once',side_effect=verify),patch.object(a,'consume',side_effect=consume):
   first=a.start_supervisor_once(connect=None,new_wiring=None,bridge=Bridge(),authority_id='7'*64,csrf_token='fixture-only',execute=True)
   second=a.start_supervisor_once(connect=None,new_wiring=None,bridge=Bridge(),authority_id='7'*64,csrf_token='fixture-only',execute=True)
  self.assertEqual(first['status'],'HELD_START_UNCERTAIN_NO_RETRY');self.assertEqual(second['status'],'HELD_REJECTED_NO_RETRY');self.assertEqual(calls,['DURABLE_ATTEMPT','HTTP_START'])
 def test_http_lost_ack_never_replayed(self):self.start_case()
 def test_success_ack_but_readback_failed_never_replayed(self):self.start_case(True)
 def test_vertical_worker_ready_before_web_enable(self):
  g,now=self.fixture()
  class Bridge:
   worker_up=True;web_enabled=False;running=False
   def fetch_service(self,service):return dict(account_id='fixture',service={'id':service,'suspended':'not_suspended' if service=='web' or self.worker_up else 'suspended'},fetched_at=datetime.now(timezone.utc))
   def fetch_runtime_state(self,service):return dict(protocol_version=1,service_id=service,code_sha=a.s.CODE,observed_at=datetime.now(timezone.utc),supervisor_running=self.running,supervisor_enabled=self.web_enabled,refresh_enabled=True,admission_configured=True,admission_enabled=self.running,run_id=g['run'],cancel_enabled=self.web_enabled,reschedule_enabled=self.web_enabled)
  with patch.dict(sys.modules,{'authenticated_bridge':types.SimpleNamespace(AuthenticatedBridge=Bridge)}):
   b=Bridge();a.observe(b,g,ready_config=True,web_enabled=False)
   with self.assertRaises(PermissionError):a.observe(b,g,ready_config=True)
   b.web_enabled=True;a.observe(b,g,ready_config=True)
   b.running=True;a.observe(b,g,ready_config=True,running=True)
   b.worker_up=False
   with self.assertRaises(PermissionError):a.observe(b,g,ready_config=True,running=True)
 def test_policy_phase_requires_stopped_worker_and_web(self):
  g,now=self.fixture()
  class Bridge:
   def fetch_service(self,service):return dict(account_id='fixture',service={'id':service,'suspended':'not_suspended'},fetched_at=datetime.now(timezone.utc))
  with patch.dict(sys.modules,{'authenticated_bridge':types.SimpleNamespace(AuthenticatedBridge=Bridge)}):
   with self.assertRaises(PermissionError):a.observe(Bridge(),g)
 def test_post_start_readback_may_cross_T0_but_never_T1(self):
  self.fence(before_start=False,opens_offset=timedelta(seconds=-1))
  with self.assertRaises(PermissionError):self.fence(before_start=True,opens_offset=timedelta(seconds=-1))
  with self.assertRaises(PermissionError):self.fence(before_start=False,opens_offset=timedelta(hours=-2),closes_offset=timedelta(0))
 def pipeline_window(self,start_offset=timedelta(minutes=4),stop_offset=timedelta(hours=2)):
  g,now=self.fixture();t0=now+timedelta(minutes=5);t1=t0+timedelta(hours=2);queries=[];closed=[]
  class Wiring:
   approved_by='actor';read_hash=bytes.fromhex(g['group']);reader=types.SimpleNamespace(fields={'clinic_id':'fixture'})
  class Cursor:
   def __init__(self):self.rows=iter([(t0,t1,g['run']),(t0,t1,False),(now,)])
   def __enter__(self):return self
   def __exit__(self,*args):pass
   def execute(self,*args):queries.append(args[0])
   def fetchone(self):return next(self.rows)
  class Connection:
   def cursor(self):return Cursor()
   def rollback(self):closed.append('rollback')
   def close(self):closed.append('close')
  with patch.dict(sys.modules,{'concrete_wiring':types.SimpleNamespace(PrivateRuntimeWiring=Wiring)}),patch.object(a,'connect_owned',return_value=Connection()),patch.object(a,'grant',return_value=(g,'actor',t0)),patch.object(a,'lineage',return_value={'finite':{'T0':t0.isoformat(),'T1':t1.isoformat()}}):
   result=a.verify_pipeline_window(connect=None,new_wiring=Wiring(),authority_id='7'*64,start_before=now+start_offset,stop_by=now+stop_offset)
  self.assertEqual(closed,['rollback','close']);self.assertTrue(all(q.startswith('SELECT ') for q in queries));return result
 def test_pipeline_window_is_bound_readonly_without_cleanup_authority(self):
  result=self.pipeline_window();self.assertFalse(result['cleanup_authority_checked'])
 def test_pipeline_window_rejects_late_start_or_late_stop(self):
  with self.assertRaises(PermissionError):self.pipeline_window(start_offset=timedelta(minutes=6))
  with self.assertRaises(PermissionError):self.pipeline_window(stop_offset=timedelta(hours=3))
 def test_no_fake_readiness_claim_reset_or_provider_refresh(self):
  from pathlib import Path
  source=Path(a.__file__).read_text()
  for forbidden in ('attest_ready(',"SET refresh_ready_until=",'SET execution_claim_nonce=','refresh_token','requests.post','_claim_execution('):self.assertNotIn(forbidden,source)
if __name__=='__main__':unittest.main()
