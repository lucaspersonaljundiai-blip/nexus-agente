import copy,hashlib,importlib.util,json,os,sys,tempfile,types,unittest
from pathlib import Path
from datetime import datetime,timedelta,timezone
from unittest.mock import patch
import rollover as r

def fixture():
 now=datetime.now(timezone.utc);t0=now+timedelta(minutes=5);t1=t0+timedelta(hours=2)
 p=dict(code_sha=r.CODE,implementation_sha256=r.DIGEST,approval_ref='NEW-explicit-user-approval',approved_by='operator',deployment_ref='deployment',custodian_nonce='b'*64,T0=t0.isoformat(),T1=t1.isoformat(),P=now.isoformat(),A=(t1+timedelta(seconds=90)).isoformat(),approval_expires_at=t0.isoformat(),config=dict(source_ref='source',revision=2,previous_revision=1,digest='c'*64),preimages={k:'a'*64 for k in r.TABLES},operations={k:True for k in ('read','create','cancel','reschedule','refresh_read','refresh_write')})
 oldrun='prep-'+'1'*32;newrun='prep-'+'2'*32
 old=dict(lock_anchor=True,group_id='a'*64,clinic_id='nexus-piloto',run_id=oldrun,generation=1,state='RUNNING',owner_nonce=None,maintenance_until=None,authority_until=(now-timedelta(minutes=3)).isoformat(),read_refresh_authorized=True,write_refresh_authorized=True,refresh_ready_until=None,custodian_nonce='c'*64)
 packet=dict(finite=p,old_run=oldrun,new_run=newrun,old_fence=old,old_approvals_sha256='a'*64,old_history_sha256='b'*64,old_policies_sha256='c'*64,scope_config_preimage={'source_ref':'source','revision':2,'digest':'c'*64},external_evidence='')
 receipt=dict(archive_sha256=r.f.sha(r.archive_bundle(packet)),readback_sha256=r.f.sha(r.archive_bundle(packet)),persisted_outside_worker=True,reference='verified-external-private-artifact',verified_by='fixture-operator',verified_at=now.isoformat(),approved_snapshot_retention=True,sole_executor=True,other_writers_excluded=True)
 packet['external_evidence']=r.f.sha(receipt)
 return packet,receipt,now

def policy_rows(oldrun):
 return [(table,name,'r',True,True,"(run_id = '"+oldrun+"'::text)",None,True,True,True) for table,name in sorted(r.POLICIES)]+[('public.other','unchanged','r',True,True,'true',None,True,True,True)]
class Tests(unittest.TestCase):
 def test_valid_successor_gen_increment_fenceT1(self):
  p,e,n=fixture();r.validate_successor(p,n);r.verify_external_evidence(p,e);after=r.planned_fence(p)
  self.assertEqual(after['generation'],2);self.assertEqual(after['authority_until'],p['finite']['T1']);self.assertNotEqual(after['authority_until'],p['finite']['A'])
 def test_config_successor_or_exact_current_only(self):
  p,e,n=fixture();p['finite']['config'].update(revision=3,previous_revision=2,digest='d'*64);r.validate_successor(p,n)
  p['scope_config_preimage']['revision']=1
  with self.assertRaises(PermissionError):r.validate_successor(p,n)
 def test_same_run_and_nonce_and_unexpired_fail(self):
  for field in ('run','nonce','expiry'):
   p,e,n=fixture()
   if field=='run':p['new_run']=p['old_run']
   if field=='nonce':p['finite']['custodian_nonce']=p['old_fence']['custodian_nonce']
   if field=='expiry':p['old_fence']['authority_until']=n.isoformat()
   with self.assertRaises(PermissionError):r.validate_successor(p,n)
 def test_unknown_owner_readiness_generation_rejected(self):
  for k,v in [('state','UNKNOWN'),('owner_nonce','d'*64),('refresh_ready_until','expired'),('generation',True),('generation',9223372036854775807)]:
   p,e,n=fixture();p['old_fence'][k]=v
   with self.assertRaises(PermissionError):r.validate_successor(p,n)
 def test_snapshot_tamper_and_unverified_storage_fail(self):
  for mutation in ('before','after','receipt','storage'):
   p,e,n=fixture()
   if mutation=='before':p['old_fence']['generation']=2
   if mutation=='after':p['finite']['T1']=(n+timedelta(hours=3)).isoformat()
   if mutation=='receipt':e['readback_sha256']='0'*64
   if mutation=='storage':e['persisted_outside_worker']=False
   with self.assertRaises(PermissionError):r.verify_external_evidence(p,e)
 def test_exact_seven_policy_literals_only(self):
  p,e,n=fixture();before=policy_rows(p['old_run']);after=r.successor_policies(before,p['old_run'],p['new_run'])
  self.assertEqual(sum(a!=b for a,b in zip(before,after)),7);self.assertEqual(before[-1],after[-1]);self.assertTrue(all(p['old_run'] not in a[5] for a in after))
 def test_policy_missing_extra_run_duplicate_or_shape_fail(self):
  p,e,n=fixture();base=policy_rows(p['old_run'])
  cases=[base[1:],base+[base[0]],base[:-1]+[(*base[-1][:5],"run_id='"+p['old_run']+"'::text",*base[-1][6:])]]
  for rows in cases:
   with self.assertRaises(PermissionError):r.successor_policies(rows,p['old_run'],p['new_run'])
 def test_consumed_old_claim_is_preserved_not_reused(self):
  p,e,n=fixture();row=dict(run_id=p['old_run'],custodian_nonce=p['old_fence']['custodian_nonce'],reference='OLD-approval',approved_until=(n-timedelta(minutes=5)).isoformat(),authority_valid_until=(n-timedelta(minutes=3)).isoformat(),run_closes_at=(n-timedelta(minutes=5)).isoformat(),execution_claim_nonce='d'*64,execution_claimed_at=(n-timedelta(hours=2)).isoformat());original=copy.deepcopy(row)
  r.assert_old_approval(p,[row],n);self.assertEqual(row,original)
  for key,value in [('execution_claim_nonce',None),('reference',p['finite']['approval_ref']),('authority_valid_until',p['finite']['A'])]:
   bad=dict(row);bad[key]=value
   with self.assertRaises(PermissionError):r.assert_old_approval(p,[bad],n)
 def test_CAS_concurrency_mismatch_fails_no_second_write(self):
  p,e,n=fixture();calls=[]
  class Cur:
   def execute(self,*a):calls.append(a)
   def fetchone(self):return None
  with self.assertRaises(PermissionError):r.replace_fence(Cur(),p,bytes.fromhex(p['old_fence']['group_id']))
  self.assertEqual(len(calls),1);self.assertIn('generation=generation+1',calls[0][0]);self.assertNotIn('execution_claim',calls[0][0])
 def test_actual_CAS_output_passes_real_runtime_decoder(self):
  p,e,n=fixture();after=r.planned_fence(p)
  class Cur:
   def __init__(self):self.rows=iter([tuple(bytes.fromhex(after[k]) if k=='group_id' else r.f.instant(after[k]) if k=='authority_until' else after[k] for k in r.FENCE_COLS),None])
   def execute(self,*args):pass
   def fetchone(self):return next(self.rows)
  r.replace_fence(Cur(),p,bytes.fromhex(p['old_fence']['group_id']))
  src=Path(os.environ.get('NEXUS_SUCCESSOR_SOURCE_ROOT',str(Path(__file__).parent/'exact-runtime-62')))/'nexus_integrado/nexus_adaptacao/pilot_refresh_fence_pg.py';self.assertEqual(hashlib.sha256(src.read_bytes()).hexdigest(),json.loads(Path(__file__).with_name('source-map.json').read_text())['runtime/pilot_refresh_fence_pg.py'])
  spec=importlib.util.spec_from_file_location('fence',src);m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
  class Decoder:
   def __init__(self):self.rows=iter([(after['generation'],'RUNNING',None,None,r.f.instant(after['authority_until']),r.f.instant(p['finite']['T0']),r.f.instant(p['finite']['T1']),True,True,None,after['custodian_nonce']),(n,)])
   def execute(self,*args):pass
   def fetchone(self):return next(self.rows)
  m.PostgresPilotRefreshFence(connect=lambda:None,group_id=b'g'*32,clinic_id='nexus-piloto',run_id=p['new_run'],principal='fixture',mode='maintenance',enabled=True)._row(Decoder())
 def exercise(self,unknown=False):
  p,e,n=fixture();calls=[]
  class Cur:
   statusmessage='COMMIT'
   def __enter__(self):return self
   def __exit__(self,*a):pass
   def execute(self,q):
    calls.append(q)
    if unknown:raise TimeoutError('DO_NOT_LOG')
  class Conn:
   def cursor(self):return Cur()
   def rollback(self):calls.append('rollback')
   def close(self):calls.append('close')
  common=types.SimpleNamespace(configuration=lambda env:('dsn',r.OWNER,{}),connect_private=lambda dsn:Conn())
  with tempfile.TemporaryDirectory() as d,patch.dict(sys.modules,{'common':common}),patch.object(r,'guard'),patch.object(r,'stage',return_value={'provider_called':False,'ready':False}):
   os.chmod(d,0o700);path=Path(d)/'once';result=r.apply_once({},p,e,path,ack=r.ACK)
   with self.assertRaises(FileExistsError):r.apply_once({},p,e,path,ack=r.ACK)
  return result,calls
 def test_unknown_commit_never_rollback_or_retry(self):
  result,calls=self.exercise(True);self.assertEqual(result['status'],'RECONCILIATION_REQUIRED_NO_RETRY');self.assertNotIn('rollback',calls)
 def test_stage_failure_rolls_back_without_commit(self):
  p,e,n=fixture();calls=[]
  class Conn:
   def cursor(self):return types.SimpleNamespace()
   def rollback(self):calls.append('rollback')
   def close(self):calls.append('close')
  common=types.SimpleNamespace(configuration=lambda env:('dsn',r.OWNER,{}),connect_private=lambda dsn:Conn())
  with tempfile.TemporaryDirectory() as d,patch.dict(sys.modules,{'common':common}),patch.object(r,'guard'):
   os.chmod(d,0o700);out=r.apply_once({},p,e,Path(d)/'once',ack=r.ACK)
  self.assertEqual(out['status'],'ABORTED_NO_RETRY');self.assertEqual(calls,['rollback','close'])
 def test_policy_readback_mismatch_stops(self):
  p,e,n=fixture();before=policy_rows(p['old_run']);after=r.successor_policies(before,p['old_run'],p['new_run']);calls=[]
  cur=types.SimpleNamespace(execute=lambda q:calls.append(q))
  with patch.object(r,'read_policies',return_value=before),self.assertRaises(PermissionError):r.retarget_policies(cur,before,after)
  self.assertEqual(len(calls),7);self.assertTrue(all(q.startswith('ALTER POLICY ') for q in calls))
 def test_commit_ACK_preserves_once_marker(self):self.assertEqual(self.exercise()[0]['status'],'COMMIT_ACKNOWLEDGED_NOT_READY')
 def test_static_no_delete_claim_reset_grant_provider(self):
  s=Path(r.__file__).read_text()
  for forbidden in ['DELETE FROM','TRUNCATE ','CREATE TABLE','GRANT ','UPDATE nexus_pilot_refresh_v1.private_approvals','urlopen','requests.','refresh_token','access_token']:self.assertNotIn(forbidden,s)
if __name__=='__main__':unittest.main()
