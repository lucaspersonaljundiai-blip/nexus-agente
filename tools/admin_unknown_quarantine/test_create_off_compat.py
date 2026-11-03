import copy,unittest
from pathlib import Path
import closed_stage as s
import finite_authorities as f
from test_closed_stage import fixture

class Compatibility(unittest.TestCase):
 def packet(self):
  p,n=fixture();p['finite'].update(code_sha=f.CREATE_OFF_CODE,implementation_sha256=f.CREATE_OFF_DIGEST)
  p['finite']['operations'].update(create=False,cancel=False,reschedule=False)
  return p,n
 def test_exact_target_and_restricted_scope(self):
  p,n=self.packet();before=copy.deepcopy(p);s.validate_successor(p,n,create_disabled_target=True);self.assertEqual(p,before)
 def test_new_target_rejected_by_default(self):
  p,n=self.packet()
  with self.assertRaises(PermissionError):s.validate_successor(p,n)
 def test_old_target_rejected_in_new_mode(self):
  p,n=fixture()
  with self.assertRaises(PermissionError):s.validate_successor(p,n,create_disabled_target=True)
 def test_mixed_pins_rejected(self):
  for k,v in [('code_sha',f.CODE),('implementation_sha256',f.DIGEST),('code_sha','0'*40),('implementation_sha256','0'*64)]:
   p,n=self.packet();p['finite'][k]=v
   with self.assertRaises(PermissionError):s.validate_successor(p,n,create_disabled_target=True)
 def test_operational_scope_cannot_leak(self):
  for k in ('create','cancel','reschedule'):
   p,n=self.packet();p['finite']['operations'][k]=True
   with self.assertRaises(PermissionError):s.validate_successor(p,n,create_disabled_target=True)
 def test_wrong_mode_type(self):
  for mode in (1,None,'true'):
   p,n=self.packet()
   with self.assertRaises(PermissionError):s.validate_successor(p,n,create_disabled_target=mode)
 def test_unknown_cannot_skip_close(self):
  p,n=self.packet();p['old_fence']['state']='UNKNOWN'
  with self.assertRaises(PermissionError):s.validate_successor(p,n,create_disabled_target=True)
 def test_old_claim_cannot_be_reused(self):
  p,n=self.packet();p['finite']['custodian_nonce']=p['closure']['old_claim']
  with self.assertRaises(PermissionError):s.validate_successor(p,n,create_disabled_target=True)
 def test_target_bound_to_archived_packet(self):
  p,n=self.packet();old=copy.deepcopy(p);old['finite']['implementation_sha256']=f.DIGEST
  self.assertNotEqual(s.archive_bundle(p)['finite_packet_sha256'],s.archive_bundle(old)['finite_packet_sha256'])
 def test_closed_cas_and_no_readiness_remain(self):
  p,n=self.packet();r=s.planned_fence(p);self.assertEqual(r['generation'],3);self.assertIsNone(r['refresh_ready_until']);self.assertEqual(p['old_fence']['state'],'CLOSED')
 def test_historical_reader_and_close_unchanged(self):
  import os
  base=Path(os.environ.get('NEXUS_ADMIN_BASELINE_ROOT','/workspace/shared/nexus-recovery-three-table-local-20261102'))
  for name in ('historical_snapshot.py','verify_runtime62.py','close_entrypoint.py'):
   self.assertEqual((Path(s.__file__).parent/name).read_bytes(),(base/name).read_bytes())

class ExpiryBoundary(unittest.TestCase):
 packet=Compatibility.packet
 def test_expired_history_only_new_restricted_context(self):
  from types import SimpleNamespace
  from datetime import timedelta
  import closed_successor as c
  p,n=self.packet();h=SimpleNamespace(read=SimpleNamespace(expires_at=n-timedelta(days=1)),write=SimpleNamespace(expires_at=n-timedelta(days=1)))
  c.validate_historical_expiry(h,n,p)
  old,n=fixture()
  with self.assertRaises(PermissionError):c.validate_historical_expiry(h,n,old)
 def test_expired_history_cannot_expand_scope(self):
  import closed_successor as c
  p,n=self.packet();p['finite']['operations']['create']=True
  with self.assertRaises(PermissionError):c.validate_historical_expiry(None,n,p)

class GrantBoundary(unittest.TestCase):
 def test_restricted_target_requires_fresh_component_bound_grant(self):
  from test_closed_successor import Tests
  import closed_successor as c
  def target(row):
   p=row[0]['packet']['finite'];p.update(code_sha=f.CREATE_OFF_CODE,implementation_sha256=f.CREATE_OFF_DIGEST);p['operations'].update(create=False,cancel=False,reschedule=False)
  grant=Tests().grant(target);self.assertTrue(c.create_disabled_target(grant[0]['packet']))
  def stale(row):target(row);row[0]['component_sha256']='0'*64
  with self.assertRaises(PermissionError):Tests().grant(stale)
 def test_unrestricted_target_grant_denied(self):
  from test_closed_successor import Tests
  def mutate(row):row[0]['packet']['finite'].update(code_sha=f.CREATE_OFF_CODE,implementation_sha256=f.CREATE_OFF_DIGEST)
  with self.assertRaises(PermissionError):Tests().grant(mutate)

class MaterializerBoundary(unittest.TestCase):
 def plan(self):
  import json
  from test_deterministic_authorities import plan_fixture
  p,n=plan_fixture();t=p['child_authority_templates'];x=t['successor']['packet_template']['finite']
  x.update(code_sha=f.CREATE_OFF_CODE,implementation_sha256=f.CREATE_OFF_DIGEST);x['operations'].update(create=False,cancel=False,reschedule=False)
  t['allow_activation_authority']=False;t['activation']['operations']=dict(create=False,cancel=False,reschedule=False)
  for k in ('web_cancel_activate','web_reschedule_activate'):p['actions'][k]['value']='0'
  m=json.loads(p['actions']['worker_manifest']['value']);m['code_hash']=f.CREATE_OFF_DIGEST;p['actions']['worker_manifest']['value']=json.dumps(m)
  p['order']=['close','materialize_successor','successor'];p['step_digests']={k:p['step_digests'][k] for k in p['order']}
  return p,n
 def test_restricted_template_passes(self):
  import deterministic_authorities as d
  p,n=self.plan();self.assertEqual(d.templates(p)[1]['operations'],dict(create=False,cancel=False,reschedule=False))
 def test_activation_and_extra_step_rejected(self):
  import deterministic_authorities as d
  for mutate in (lambda p:p['child_authority_templates'].__setitem__('allow_activation_authority',True),lambda p:p['order'].append('start'),lambda p:p['child_authority_templates']['activation']['operations'].__setitem__('create',True)):
   p,n=self.plan();mutate(p)
   with self.assertRaises(PermissionError):d.templates(p)
 def test_activation_materializer_denied_before_connect(self):
  from types import SimpleNamespace
  import deterministic_authorities as d
  p,n=self.plan()
  with self.assertRaises(PermissionError):d.materialize_activation(ledger=SimpleNamespace(plan=p),new_wiring=None,bridge=None,execute=True)
 def test_exact_parent_grant_restricted_mode(self):
  from unittest.mock import patch
  from test_deterministic_authorities import PipelineLedger,ParentCursor
  import deterministic_authorities as d
  p,n=self.plan();l=PipelineLedger(connect=None,owner='owner',runtime_role='runtime',pipeline_id='6'*64,plan=p,implementation_sha256='a'*64,execute=True)
  with patch('recovery_pipeline.implementation_digest',return_value='a'*64):self.assertEqual(d.parent(ParentCursor(l,n),l)[0]['authority_id'],p['successor_id'])

if __name__=='__main__':unittest.main()
