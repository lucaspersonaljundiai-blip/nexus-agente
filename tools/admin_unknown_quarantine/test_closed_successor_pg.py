"""Prepared PG continuation fixture; NOT executed. No socket absent opt-in.

Uses existing integral CLOSE fixture to produce genuine CLOSED+audit, not a state
label forged to satisfy successor. Then tests the concrete new same-TX stage.
Requires separately authorized disposable PG plus exact CLOSE/helper source paths.
This stage fixture does NOT yet exercise apply_once with real HTTP/fs transport.
"""
import copy,importlib.util,os,sys,unittest
from pathlib import Path
from unittest.mock import patch
import closed_stage as s
ENABLED=os.environ.get('NEXUS_CLOSED_SUCCESSOR_PG')=='local-disposable-source62-only'
@unittest.skipUnless(ENABLED,'PG not authorized/enabled; no socket attempted')
class ClosedSuccessorPG(unittest.TestCase):
 @classmethod
 def setUpClass(cls):
  root=Path(__file__).resolve().parent;required=root/'test_concrete_quarantine_pg.py'
  if not (root/'administrative_REVIEW_ONLY.sql').is_file():raise PermissionError('Typed three-table schema fixture required')
  if not root.is_absolute() or not required.is_file():raise PermissionError('Explicit CLOSE fixture required')
  sys.path.insert(0,str(root));cls.addClassCleanup(sys.path.remove,str(root))
  spec=importlib.util.spec_from_file_location('closed_fixture',required);m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m);cls.base=m.IntegralQuarantinePG
  cls.base.setUpClass.__func__(cls)
  # Delegate fixture-only helper methods, not inherited test cases.
  for name in ('seed_unknown_with_real_envelopes','prepare_real_close_authority','actual_state'):
   setattr(cls,name,getattr(cls.base,name))
 def setUp(self):
  from transactional_adapter import QuarantineAdapter
  self.base.setUp(self)
  # The CLOSE-only base does not need participants. Succession does: seed the
  # same four wholly synthetic consent records as the pinned successor fixture.
  # Never bypass the production count/distinct/confirmed-consent guard.
  import hashlib
  with self.legacy.owner() as raw:
   self.assertEqual(raw.execute('SELECT count(*) FROM public.nexus_family_pilot_contacts WHERE clinic_id=%s',(self.legacy.CLINIC,)).fetchone(),(0,))
   for i,role in enumerate(('PAI','ESPOSA','MAE','IRMA')):
    self.legacy.insert(raw,'public.nexus_family_pilot_contacts',dict(clinic_id=self.legacy.CLINIC,role=role,contact_digest=hashlib.sha256(('synthetic-'+str(i)).encode()).hexdigest(),consent_confirmed=True))
  p=patch.object(s,'OWNER',self.legacy.OWNER);p.start();self.addCleanup(p.stop)
  out=QuarantineAdapter(self.custody).close_once(self.rid)
  self.assertEqual(out.status,'CLOSED_QUARANTINED_NOT_OPERATIONAL')
  f=self.fixture
  with self.legacy.owner() as raw:
   cur=self.legacy.TargetCursor(raw.cursor())
   fence,approvals,history=s.read_old_metadata(cur,f.group,self.legacy.CLINIC)
   policies=s.read_policies(cur);pre=s.f.capture(cur,f.ids)
   audit=raw.execute("SELECT to_jsonb(a) FROM nexus_admin_recovery_v1.audit a WHERE purpose='CLOSE_UNKNOWN_ONLY' AND phase='close'").fetchone()[0]
   attempt=raw.execute("SELECT to_jsonb(a) FROM nexus_admin_recovery_v1.attempts a WHERE purpose='CLOSE_UNKNOWN_ONLY' AND phase='close'").fetchone()[0]
  scope=f.store._open('operator-pilot-scope-v1',f.ids['scope'],pre['scope'][4:])
  finite=copy.deepcopy(f.packet);finite['preimages']={k:s.f.sha(v) for k,v in pre.items()}
  self.packet=dict(finite=finite,old_run=self.legacy.RUN,new_run='prep-'+'b'*32,old_fence=fence,old_approvals_sha256=s.f.sha(approvals),old_history_sha256=s.f.sha(history),old_policies_sha256=s.f.sha(policies),scope_config_preimage=dict(source_ref=scope['source_ref'],revision=scope['config_revision'],digest=scope['config_digest']),external_evidence='1'*64,closure=dict(reconciliation_id=self.rid,audit_sha256=s.f.sha(audit),attempt_sha256=s.f.sha(attempt),old_claim='e'*64))
 def test_stage_closed_to_distinct_context_remains_blocked(self):
  with self.legacy.owner() as raw:
   try:
    out=s.stage(self.legacy.TargetCursor(raw.cursor()),self.fixture.env,self.packet)
    self.assertFalse(out['ready']);self.assertFalse(out['create_enabled'])
    row=raw.execute('SELECT run_id,generation,state,owner_nonce,refresh_ready_until FROM nexus_pilot_refresh_v1.fences').fetchone()
    self.assertEqual(row,(self.packet['new_run'],3,'RUNNING',None,None))
    self.assertEqual(raw.execute('SELECT create_authorized,cancel_authorized,reschedule_authorized FROM nexus_google_write_policy_v1.policies').fetchone(),(False,False,False))
   finally:raw.rollback()
  self.assertEqual(self.actual_state(),('CLOSED',1,1))
 def test_missing_closure_preimage_blocks(self):
  self.packet['closure']['audit_sha256']='0'*64
  with self.legacy.owner() as raw:
   try:
    with self.assertRaises(PermissionError):s.stage(self.legacy.TargetCursor(raw.cursor()),self.fixture.env,self.packet)
   finally:raw.rollback()
  self.assertEqual(self.actual_state(),('CLOSED',1,1))
 def test_unknown_is_not_relabelled_as_running(self):
  self.packet['old_fence']['state']='UNKNOWN'
  with self.legacy.owner() as raw:
   try:
    with self.assertRaises(PermissionError):s.stage(self.legacy.TargetCursor(raw.cursor()),self.fixture.env,self.packet)
   finally:raw.rollback()
  self.assertEqual(self.actual_state(),('CLOSED',1,1))
 def test_cross_purpose_attempt_cannot_use_close_authority(self):
  import psycopg
  with self.legacy.owner() as raw:
   try:
    with self.assertRaises(psycopg.errors.ForeignKeyViolation):
     raw.execute("INSERT INTO nexus_admin_recovery_v1.attempts(authority_id,purpose,phase,group_id,run_id,consumed_at) VALUES(%s,'ACTIVATE_SUCCESSOR_AND_START','policy',%s,%s,clock_timestamp())",(self.rid,self.fixture.group,self.packet['new_run']))
   finally:raw.rollback()
 def test_successor_target_replay_rejected_under_different_authority(self):
  import psycopg
  with self.legacy.owner() as raw:
   try:
    for aid in ('7'*64,'8'*64):
     raw.execute("INSERT INTO nexus_admin_recovery_v1.authorities(authority_id,purpose,payload,approved_by,valid_until) VALUES(%s,'SUCCEED_CLOSED_ONLY','{\"action\":\"SUCCEED_CLOSED_ONLY\"}'::jsonb,'fixture',clock_timestamp()+interval '1 minute')",(aid,))
    sql="INSERT INTO nexus_admin_recovery_v1.attempts(authority_id,purpose,phase,group_id,old_run,old_generation,new_run,packet_sha256,consumed_at) VALUES(%s,'SUCCEED_CLOSED_ONLY','successor',%s,%s,2,%s,%s,clock_timestamp())"
    raw.execute(sql,('7'*64,self.fixture.group,self.packet['old_run'],self.packet['new_run'],'a'*64))
    with self.assertRaises(psycopg.errors.UniqueViolation):raw.execute(sql,('8'*64,self.fixture.group,self.packet['old_run'],self.packet['new_run'],'a'*64))
   finally:raw.rollback()
 def test_activation_receipt_requires_real_successor_foreign_key(self):
  import psycopg
  with self.legacy.owner() as raw:
   try:
    aid='7'*64
    raw.execute("INSERT INTO nexus_admin_recovery_v1.authorities(authority_id,purpose,payload,approved_by,valid_until) VALUES(%s,'ACTIVATE_SUCCESSOR_AND_START','{\"action\":\"ACTIVATE_SUCCESSOR_AND_START\"}'::jsonb,'fixture',clock_timestamp()+interval '1 minute')",(aid,))
    raw.execute("INSERT INTO nexus_admin_recovery_v1.attempts(authority_id,purpose,phase,group_id,run_id,consumed_at) VALUES(%s,'ACTIVATE_SUCCESSOR_AND_START','policy',%s,%s,clock_timestamp())",(aid,self.fixture.group,self.packet['new_run']))
    with self.assertRaises(psycopg.errors.ForeignKeyViolation):
     raw.execute("INSERT INTO nexus_admin_recovery_v1.audit(authority_id,purpose,phase,successor_id,result,recorded_at) VALUES(%s,'ACTIVATE_SUCCESSOR_AND_START','policy',%s,'{}'::jsonb,clock_timestamp())",(aid,'9'*64))
   finally:raw.rollback()
 def test_typed_receipts_are_append_only(self):
  import psycopg
  for table in ('attempts','audit'):
   for statement in (f"UPDATE nexus_admin_recovery_v1.{table} SET phase=phase WHERE authority_id=%s",f"DELETE FROM nexus_admin_recovery_v1.{table} WHERE authority_id=%s",f"TRUNCATE nexus_admin_recovery_v1.{table} CASCADE"):
    with self.legacy.owner() as raw:
     try:
      with self.assertRaises(psycopg.errors.RaiseException):raw.execute(statement,(self.rid,) if '%s' in statement else None)
     finally:raw.rollback()
  self.assertEqual(self.actual_state(),('CLOSED',1,1))
 def test_narrow_authority_cannot_admit_control_phase(self):
  import psycopg
  with self.legacy.owner() as raw:
   try:
    with self.assertRaises(psycopg.errors.CheckViolation):
     raw.execute("INSERT INTO nexus_admin_recovery_v1.attempts(authority_id,purpose,phase,group_id,run_id,generation,authority_preimage_sha256,implementation_sha256,consumed_at) VALUES(%s,'CLOSE_UNKNOWN_ONLY','start',%s,%s,2,%s,%s,clock_timestamp())",(self.rid,self.fixture.group,self.packet['old_run'],'a'*64,'b'*64))
   finally:raw.rollback()
 def _control_authority(self,raw,aid):
  raw.execute("INSERT INTO nexus_admin_recovery_v1.authorities(authority_id,purpose,payload,approved_by,valid_until,group_id,old_run,new_run) VALUES(%s,'RECOVER_AND_START_DISTINCT_CONTEXT','{\"action\":\"RECOVER_AND_START_DISTINCT_CONTEXT\"}'::jsonb,'fixture',clock_timestamp()+interval '1 minute',%s,%s,%s)",(aid,self.fixture.group,self.packet['old_run'],self.packet['new_run']))
 def _control_attempt(self,raw,aid,phase,ordinal):
  raw.execute("INSERT INTO nexus_admin_recovery_v1.attempts(authority_id,purpose,phase,ordinal,request_sha256,consumed_at) VALUES(%s,'RECOVER_AND_START_DISTINCT_CONTEXT',%s,%s,%s,clock_timestamp())",(aid,phase,ordinal,'a'*64))
 def test_control_ack_without_exact_phase_intent_rejected(self):
  import psycopg
  for has_other_phase in (False,True):
   with self.legacy.owner() as raw:
    try:
     aid='7'*64;self._control_authority(raw,aid)
     if has_other_phase:self._control_attempt(raw,aid,'close',0)
     with self.assertRaises(psycopg.errors.ForeignKeyViolation):
      raw.execute("INSERT INTO nexus_admin_recovery_v1.audit(authority_id,purpose,phase,ordinal,payload_sha256,recorded_at) VALUES(%s,'RECOVER_AND_START_DISTINCT_CONTEXT','successor',1,%s,clock_timestamp())",(aid,'b'*64))
    finally:raw.rollback()
 def test_successor_cannot_reference_non_close_audit(self):
  import psycopg,json
  with self.legacy.owner() as raw:
   try:
    control='7'*64;aid='8'*64;self._control_authority(raw,control);self._control_attempt(raw,control,'close',0)
    raw.execute("INSERT INTO nexus_admin_recovery_v1.audit(authority_id,purpose,phase,ordinal,payload_sha256,recorded_at) VALUES(%s,'RECOVER_AND_START_DISTINCT_CONTEXT','close',0,%s,clock_timestamp())",(control,'a'*64))
    raw.execute("INSERT INTO nexus_admin_recovery_v1.authorities(authority_id,purpose,payload,approved_by,valid_until) VALUES(%s,'SUCCEED_CLOSED_ONLY','{\"action\":\"SUCCEED_CLOSED_ONLY\"}'::jsonb,'fixture',clock_timestamp()+interval '1 minute')",(aid,))
    raw.execute("INSERT INTO nexus_admin_recovery_v1.attempts(authority_id,purpose,phase,group_id,old_run,old_generation,new_run,packet_sha256,consumed_at) VALUES(%s,'SUCCEED_CLOSED_ONLY','successor',%s,%s,2,%s,%s,clock_timestamp())",(aid,self.fixture.group,self.packet['old_run'],self.packet['new_run'],'a'*64))
    before=dict(state='CLOSED',generation=2,run_id=self.packet['old_run']);after=dict(generation=3,run_id=self.packet['new_run'])
    with self.assertRaises(psycopg.errors.ForeignKeyViolation):
     raw.execute("INSERT INTO nexus_admin_recovery_v1.audit(authority_id,purpose,phase,closure_id,before_fence,after_fence,packet_sha256,result,recorded_at) VALUES(%s,'SUCCEED_CLOSED_ONLY','successor',%s,%s::jsonb,%s::jsonb,%s,'{}'::jsonb,clock_timestamp())",(aid,control,json.dumps(before),json.dumps(after),'a'*64))
   finally:raw.rollback()
 def test_activation_cannot_reference_existing_close_audit(self):
  import psycopg
  with self.legacy.owner() as raw:
   try:
    aid='7'*64
    raw.execute("INSERT INTO nexus_admin_recovery_v1.authorities(authority_id,purpose,payload,approved_by,valid_until) VALUES(%s,'ACTIVATE_SUCCESSOR_AND_START','{\"action\":\"ACTIVATE_SUCCESSOR_AND_START\"}'::jsonb,'fixture',clock_timestamp()+interval '1 minute')",(aid,))
    raw.execute("INSERT INTO nexus_admin_recovery_v1.attempts(authority_id,purpose,phase,group_id,run_id,consumed_at) VALUES(%s,'ACTIVATE_SUCCESSOR_AND_START','policy',%s,%s,clock_timestamp())",(aid,self.fixture.group,self.packet['new_run']))
    with self.assertRaises(psycopg.errors.ForeignKeyViolation):
     raw.execute("INSERT INTO nexus_admin_recovery_v1.audit(authority_id,purpose,phase,successor_id,result,recorded_at) VALUES(%s,'ACTIVATE_SUCCESSOR_AND_START','policy',%s,'{}'::jsonb,clock_timestamp())",(aid,self.rid))
   finally:raw.rollback()
 def test_duplicate_activation_phase_target_rejected(self):
  import psycopg
  with self.legacy.owner() as raw:
   try:
    for aid in ('7'*64,'8'*64):
     raw.execute("INSERT INTO nexus_admin_recovery_v1.authorities(authority_id,purpose,payload,approved_by,valid_until) VALUES(%s,'ACTIVATE_SUCCESSOR_AND_START','{\"action\":\"ACTIVATE_SUCCESSOR_AND_START\"}'::jsonb,'fixture',clock_timestamp()+interval '1 minute')",(aid,))
    sql="INSERT INTO nexus_admin_recovery_v1.attempts(authority_id,purpose,phase,group_id,run_id,consumed_at) VALUES(%s,'ACTIVATE_SUCCESSOR_AND_START','policy',%s,%s,clock_timestamp())"
    raw.execute(sql,('7'*64,self.fixture.group,self.packet['new_run']))
    with self.assertRaises(psycopg.errors.UniqueViolation):raw.execute(sql,('8'*64,self.fixture.group,self.packet['new_run']))
   finally:raw.rollback()
 def test_duplicate_control_ordinal_rejected(self):
  import psycopg
  with self.legacy.owner() as raw:
   try:
    aid='7'*64;self._control_authority(raw,aid);self._control_attempt(raw,aid,'close',0)
    with self.assertRaises(psycopg.errors.UniqueViolation):self._control_attempt(raw,aid,'successor',0)
   finally:raw.rollback()
 def test_runtime_role_has_no_admin_acl(self):
  with self.legacy.owner() as raw:
   try:
    self.assertEqual(raw.execute("SELECT has_schema_privilege('nexus_pilot_runtime_v1','nexus_admin_recovery_v1','USAGE')").fetchone(),(False,))
    for table in ('authorities','attempts','audit'):
     row=raw.execute("SELECT has_table_privilege('nexus_pilot_runtime_v1',%s,'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER'),has_any_column_privilege('nexus_pilot_runtime_v1',%s,'SELECT,INSERT,UPDATE,REFERENCES')",('nexus_admin_recovery_v1.'+table,)*2).fetchone()
     self.assertEqual(row,(False,False))
   finally:raw.rollback()
 def test_runtime_session_admin_read_is_denied(self):
  import psycopg
  # This DSN and role are from the already validated pinned local fixture;
  # its process-wide connect guard rechecks localhost disposable target.
  for table in ('authorities','attempts','audit'):
   with psycopg.connect(self.legacy.DSN,user=self.legacy.ROLE) as raw:
    try:
     with self.assertRaises(psycopg.errors.InsufficientPrivilege):
      raw.execute('SELECT * FROM nexus_admin_recovery_v1.'+table+' LIMIT 0')
    finally:raw.rollback()
if __name__=='__main__':unittest.main(verbosity=2)
