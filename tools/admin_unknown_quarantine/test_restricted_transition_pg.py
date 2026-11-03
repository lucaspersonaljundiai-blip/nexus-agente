"""Prepared core transition, DEFAULT OFF; not full HTTP/materializer integration.
Real CLOSE62 -> stage199 -> separate verified199 process. Synthetic Google only.
Both accesses are expired before CLOSE; exact fresh CLOSE-only policy opts in.
"""
import copy,json,os,subprocess,sys,time,unittest
from pathlib import Path
from datetime import datetime,timedelta,timezone
import closed_stage as s
import test_closed_successor_pg as previous
ENABLED=os.environ.get('NEXUS_RESTRICTED_TRANSITION_PG')=='local-disposable-source62-to199-only'
@unittest.skipUnless(ENABLED,'Restricted disposable PG opt-in absent; no socket attempted')
class RestrictedTransitionPG(unittest.TestCase):
 @classmethod
 def setUpClass(cls):
  previous.ClosedSuccessorPG.setUpClass.__func__(cls)
  original=cls.seed_unknown_with_real_envelopes
  def short_lived(self):
   original(self);f=self.fixture;self.expires=datetime.now(timezone.utc)-timedelta(seconds=1)
   with self.legacy.owner() as raw:
    row=raw.execute('SELECT key_id,nonce,ciphertext FROM nexus_oauth_v1.tokens WHERE binding_hash=%s',(f.group,)).fetchone()
    data=json.loads(f.deps.cipher.open('tokens',f.group,row));data['expires_at']=self.expires.isoformat()
    raw.execute('UPDATE nexus_oauth_v1.tokens SET key_id=%s,nonce=%s,ciphertext=%s WHERE binding_hash=%s',(*f.deps.cipher.seal('tokens',f.group,json.dumps(data).encode()),f.group))
    wb=f.vault._binding_fields(f.common.binding_fields(f.fields));row=raw.execute('SELECT credential_ref,enrollment_hash,key_id,nonce,ciphertext FROM nexus_google_write_oauth_v1.credentials WHERE binding_hash=%s',(wb,)).fetchone()
    data,ref,_=f.vault._decode_fields(f.common.binding_fields(f.fields),row);data['expires_at']=self.expires.isoformat()
    raw.execute('UPDATE nexus_google_write_oauth_v1.credentials SET key_id=%s,nonce=%s,ciphertext=%s WHERE binding_hash=%s',(*f.deps.cipher.seal(f.common._PURPOSE,wb+ref,json.dumps(data).encode()),wb))
  cls.seed_unknown_with_real_envelopes=short_lived
  original_authority=cls.prepare_real_close_authority
  def explicit_close_policy(self):
   original_authority(self)
   with self.legacy.owner() as raw:
    raw.execute("UPDATE nexus_admin_recovery_v1.authorities SET payload=payload || %s::jsonb WHERE authority_id=%s AND purpose='CLOSE_UNKNOWN_ONLY'",(json.dumps({'access_expiry_policy':'historical_integrity_only'}),self.rid))
  cls.prepare_real_close_authority=explicit_close_policy
 def setUp(self):
  previous.ClosedSuccessorPG.setUp(self)
  self.packet['finite'].update(code_sha=s.f.CREATE_OFF_CODE,implementation_sha256=s.f.CREATE_OFF_DIGEST)
  self.packet['finite']['operations'].update(create=False,cancel=False,reschedule=False)
 def test_expired_close_stage_then_separate_candidate(self):
  f=self.fixture
  with self.legacy.owner() as raw:
   cur=self.legacy.TargetCursor(raw.cursor());out=s.stage(cur,f.env,self.packet,create_disabled_target=True)
   self.assertFalse(out['ready']);self.assertFalse(out['create_enabled'])
  # The owner transaction committed on context exit; no claim consumed by stage.
  with self.legacy.owner() as raw:
   claims_before=raw.execute('SELECT run_id,execution_claim_nonce FROM nexus_pilot_refresh_v1.private_approvals ORDER BY run_id').fetchall()
   self.assertEqual(dict(claims_before)[self.packet['old_run']],'e'*64)
   self.assertIsNone(dict(claims_before)[self.packet['new_run']])
  self.assertLess(self.expires,datetime.now(timezone.utc))
  root=Path(os.environ['NEXUS_CREATE_OFF_SOURCE_ROOT'])
  payload=dict(candidate_root=str(root),fixture_root=str(Path(self.legacy.__file__).parent),env=f.env,finite=self.packet['finite'],run=self.packet['new_run'])
  env={k:v for k,v in os.environ.items() if not k.startswith(('PG','GIT_')) and k!='PYTHONPATH'}
  child=subprocess.run([sys.executable,'-B',str(Path(__file__).with_name('fixture_create_off_child.py'))],input=json.dumps(payload),text=True,capture_output=True,env=env,timeout=90)
  self.assertEqual(child.returncode,0,child.stderr[-2000:]);result=json.loads(child.stdout)
  self.assertEqual(result,dict(status='CREATE_DISABLED_NOT_READY',sdk_calls=2,replay_blocked=True,admission_blocked=True))
  with self.legacy.owner() as raw:
   self.assertEqual(raw.execute('SELECT run_id,state,generation,refresh_ready_until FROM nexus_pilot_refresh_v1.fences').fetchone(),(self.packet['new_run'],'RUNNING',4,None))
   self.assertEqual(raw.execute('SELECT create_authorized,cancel_authorized,reschedule_authorized FROM nexus_google_write_policy_v1.policies').fetchone(),(False,False,False))
   claims=dict(raw.execute('SELECT run_id,execution_claim_nonce FROM nexus_pilot_refresh_v1.private_approvals').fetchall());self.assertEqual(claims[self.packet['old_run']],'e'*64);self.assertIsNotNone(claims[self.packet['new_run']])
 def test_wrong_target_rolls_back_before_candidate(self):
  self.packet['finite']['implementation_sha256']='0'*64
  with self.legacy.owner() as raw:
   try:
    with self.assertRaises(PermissionError):s.stage(self.legacy.TargetCursor(raw.cursor()),self.fixture.env,self.packet,create_disabled_target=True)
   finally:raw.rollback()
  self.assertEqual(self.actual_state(),('CLOSED',1,1))
  with self.legacy.owner() as raw:
   self.assertEqual(raw.execute('SELECT count(*) FROM nexus_pilot_refresh_v1.private_approvals WHERE run_id=%s',(self.packet['new_run'],)).fetchone(),(0,))
if __name__=='__main__':unittest.main()
