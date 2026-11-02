import copy,sys,unittest
from datetime import datetime,timedelta,timezone
import closed_stage as s

def fixture():
 now=datetime.now(timezone.utc);t0=now+timedelta(minutes=5);t1=t0+timedelta(hours=2)
 p=dict(code_sha=s.CODE,implementation_sha256=s.DIGEST,approval_ref='NEW-explicit-approval',approved_by='operator',deployment_ref='deployment',custodian_nonce='b'*64,T0=t0.isoformat(),T1=t1.isoformat(),P=now.isoformat(),A=(t1+timedelta(seconds=90)).isoformat(),approval_expires_at=t0.isoformat(),config=dict(source_ref='source',revision=2,previous_revision=1,digest='c'*64),preimages={k:'a'*64 for k in s.TABLES},operations={k:True for k in ('read','create','cancel','reschedule','refresh_read','refresh_write')})
 old=dict(lock_anchor=True,group_id='a'*64,clinic_id='nexus-piloto',run_id='prep-'+'1'*32,generation=2,state='CLOSED',owner_nonce='f'*64,maintenance_until=(now-timedelta(minutes=2)).isoformat(),authority_until=(now-timedelta(minutes=3)).isoformat(),read_refresh_authorized=True,write_refresh_authorized=True,refresh_ready_until=None,custodian_nonce='c'*64)
 packet=dict(finite=p,old_run=old['run_id'],new_run='prep-'+'2'*32,old_fence=old,old_approvals_sha256='a'*64,old_history_sha256='b'*64,old_policies_sha256='c'*64,scope_config_preimage={'source_ref':'source','revision':2,'digest':'c'*64},external_evidence='a'*64,closure={'reconciliation_id':'9'*64,'audit_sha256':'a'*64,'attempt_sha256':'b'*64,'old_claim':'e'*64})
 return packet,now
class Tests(unittest.TestCase):
 def test_new_context_only_generation_and_history(self):
  p,n=fixture();original=copy.deepcopy(p);s.validate_successor(p,n);new=s.planned_fence(p)
  self.assertEqual(p,original);self.assertEqual(new['generation'],3);self.assertEqual(new['state'],'RUNNING');self.assertNotEqual(new['run_id'],p['old_run']);self.assertIsNone(new['owner_nonce']);self.assertIsNone(new['refresh_ready_until']);self.assertEqual(p['old_fence']['state'],'CLOSED')
 def test_only_closed_accepted(self):
  for state in ('UNKNOWN','RUNNING','REFRESHING','FAILED'):
   p,n=fixture();p['old_fence']['state']=state
   with self.assertRaises(PermissionError):s.validate_successor(p,n)
 def test_old_claim_owner_nonce_never_reused(self):
  for name in ('owner_nonce','custodian_nonce'):
   p,n=fixture();p['finite']['custodian_nonce']=p['old_fence'][name]
   with self.assertRaises(PermissionError):s.validate_successor(p,n)
  p,n=fixture();p['finite']['custodian_nonce']=p['closure']['old_claim']
  with self.assertRaises(PermissionError):s.validate_successor(p,n)
 def test_missing_closure_ledger_rejected(self):
  p,n=fixture();del p['closure']
  with self.assertRaises(PermissionError):s.validate_successor(p,n)
 def test_CAS_is_closed_with_original_owner_and_no_old_claim_reset(self):
  p,n=fixture();calls=[]
  class Cur:
   def execute(self,*a):calls.append(a)
   def fetchone(self):return None
  with self.assertRaises(PermissionError):s.replace_fence(Cur(),p,bytes.fromhex(p['old_fence']['group_id']))
  sql,args=calls[0];self.assertIn("AND state='CLOSED' AND owner_nonce=%s AND maintenance_until=%s",sql);self.assertIn("SET run_id=%s,generation=generation+1,state='RUNNING'",sql);self.assertNotIn('execution_claim',sql);self.assertIn(p['old_fence']['owner_nonce'],args)
 def test_scope_policies_only_replace_exact_literal(self):
  p,n=fixture();rows=[(t,k,'r',True,True,"run_id='"+p['old_run']+"'::text",None,True,True,True) for t,k in sorted(s.POLICIES)]
  out=s.successor_policies(rows,p['old_run'],p['new_run']);self.assertEqual(len(out),7)
  for before,after in zip(rows,out):self.assertEqual(before[:5],after[:5]);self.assertEqual(before[6:],after[6:]);self.assertEqual(before[5].replace(p['old_run'],p['new_run']),after[5])
 def test_sql_preserves_create_gate_false(self):
  from pathlib import Path
  src=Path(s.__file__).read_text();self.assertIn('create_authorized=FALSE,cancel_authorized=FALSE,reschedule_authorized=FALSE',src);self.assertNotIn('create_authorized=TRUE',src);self.assertNotIn('UPDATE nexus_pilot_refresh_v1.private_approvals',src)
if __name__=='__main__':unittest.main()
