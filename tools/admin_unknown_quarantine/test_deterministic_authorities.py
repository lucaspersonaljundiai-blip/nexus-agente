import copy,json,os,sys,unittest
from pathlib import Path
from datetime import datetime,timedelta,timezone
from unittest.mock import patch
try:
 from pipeline_ledger import PipelineLedger,digest
except ModuleNotFoundError:
 ROOT=Path(os.environ['NEXUS_PIPELINE_TEST_ROOT'])
 if not ROOT.is_absolute() or not ROOT.is_dir():raise PermissionError('Explicit local pipeline test root required')
 sys.path.append(str(ROOT))
 from pipeline_ledger import PipelineLedger,digest
import deterministic_authorities as d
from test_closed_stage import fixture

def plan_fixture():
 p,now=fixture();p.pop('external_evidence');p['closure']={k:p['closure'][k] for k in ('reconciliation_id','old_claim')}
 x=dict(authority_id='8'*64,approved_by='operator',valid_until=(now+timedelta(minutes=2)).isoformat(),component_sha256=d.c.implementation_digest(),packet_template=p,render_owner='fixture',worker_service='worker',web_service='web')
 y=dict(authority_id='7'*64,approved_by='operator',valid_until=(now+timedelta(minutes=2)).isoformat(),component_sha256=d.a.implementation_digest(),operations=dict(create=True,cancel=True,reschedule=True))
 t=dict(purpose='MATERIALIZE_PLANNED_RECOVERY_CHILDREN',implementation_sha256=d.implementation_digest(),allow_successor_authority=True,allow_activation_authority=True,successor=x,activation=y)
 manifest=dict(run_id=p['new_run'],custodian_nonce=p['finite']['custodian_nonce'],approved_by=p['finite']['approved_by'],code_hash=p['finite']['implementation_sha256'],deployment_ref=p['finite']['deployment_ref'])
 return dict(close_id=p['closure']['reconciliation_id'],successor_id=x['authority_id'],activation_id=y['authority_id'],old_run=p['old_run'],new_run=p['new_run'],child_authority_templates=t,actions={'worker_manifest':{'service':'worker','value':json.dumps(manifest)},'web_run':{'service':'web','value':p['new_run']},'web_cancel_activate':{'value':'1'},'web_reschedule_activate':{'value':'1'}},order=['close','materialize_successor','successor','materialize_activation'],step_digests={'close':'a'*64,'successor':'b'*64,'materialize_successor':'c'*64,'materialize_activation':'d'*64}),now
class ParentCursor:
 def __init__(self,ledger,now,*,revoked=False,expires=None):self.ledger=ledger;self.now=now;self.revoked=revoked;self.expires=expires or now+timedelta(minutes=3);self.rows=[]
 def execute(self,sql,args=None):
  l=self.ledger;p=l.plan;x=p['child_authority_templates']['successor']
  if sql=='SELECT current_user,session_user':self.rows=[(l.owner,l.owner)]
  elif sql=='SHOW transaction_isolation':self.rows=[('read committed',)]
  elif 'has_table_privilege' in sql:self.rows=[(True,False,False)]
  elif sql.startswith('SELECT payload,valid_until,revoked'):self.rows=[({'action':'RECOVER_AND_START_DISTINCT_CONTEXT','plan':p,'implementation_sha256':l.code},self.expires,self.revoked)]
  elif sql=='SELECT clock_timestamp()':self.rows=[(self.now,)]
  elif sql.startswith('SELECT group_id,old_run,new_run,purpose'):self.rows=[(bytes.fromhex(x['packet_template']['old_fence']['group_id']),p['old_run'],p['new_run'],'RECOVER_AND_START_DISTINCT_CONTEXT','operator',self.expires,self.revoked)]
  else:raise AssertionError(sql)
 def fetchone(self):return self.rows.pop(0) if self.rows else None
class Tests(unittest.TestCase):
 def test_exact_template_accepts_no_derivable_receipt_in_input(self):
  p,_=plan_fixture();x,y=d.templates(p);self.assertEqual(set(x['packet_template']['closure']),{'reconciliation_id','old_claim'})
 def test_template_cannot_expand_operations_ids_actor_or_code(self):
  mutations=[lambda t:t['activation']['operations'].__setitem__('delete',True),lambda t:t['successor'].__setitem__('authority_id','0'*64),lambda t:t['activation'].__setitem__('approved_by','someone'),lambda t:t.__setitem__('implementation_sha256','0'*64),lambda t:t.__setitem__('allow_activation_authority',1)]
  for mutate in mutations:
   p,_=plan_fixture();mutate(p['child_authority_templates'])
   with self.assertRaises(PermissionError):d.templates(p)
 def test_precomputed_receipt_hash_in_template_rejected(self):
  p,_=plan_fixture();p['child_authority_templates']['successor']['packet_template']['closure']['audit_sha256']='0'*64
  with self.assertRaises(PermissionError):d.templates(p)
 def parent(self,*,revoked=False,expired=False,child_too_long=False):
  p,now=plan_fixture()
  if child_too_long:p['child_authority_templates']['successor']['valid_until']=(now+timedelta(hours=1)).isoformat()
  ledger=PipelineLedger(connect=None,owner='owner',runtime_role='runtime',pipeline_id='6'*64,plan=p,implementation_sha256='a'*64,execute=True)
  cur=ParentCursor(ledger,now,revoked=revoked,expires=now-timedelta(seconds=1) if expired else None)
  with patch('recovery_pipeline.implementation_digest',return_value='a'*64):return d.parent(cur,ledger)
 def test_live_exact_parent(self):self.assertEqual(self.parent()[0]['authority_id'],'8'*64)
 def test_revoked_parent_rejected(self):
  with self.assertRaises(PermissionError):self.parent(revoked=True)
 def test_expired_parent_rejected(self):
  with self.assertRaises(PermissionError):self.parent(expired=True)
 def test_child_ttl_must_not_exceed_parent(self):
  with self.assertRaises(PermissionError):self.parent(child_too_long=True)
 def ack(self,rows):
  p,_=plan_fixture();ledger=type('L',(),{'id':'6'*64,'plan':p})()
  class Cur:
   def execute(self,*args):pass
   def fetchall(self):return rows
  return d.acknowledged(Cur(),ledger,'close')
 def test_ack_absent_intent_only_and_unknown_receipt_rejected(self):
  for rows in ([],[('INTENT',0,'a'*64)],[('ACK',0,'0'*64),('INTENT',0,'a'*64)]):
   with self.assertRaises(PermissionError):self.ack(rows)
 def test_exact_successful_ack_required_with_intent(self):
  receipt=digest(dict(status='CLOSED_QUARANTINED_NOT_OPERATIONAL',stage='closed_quarantined',operational=False,retry_allowed=False))
  self.ack([('ACK',0,receipt),('INTENT',0,'a'*64)])
 def test_materializer_requires_its_committed_intent_without_ack(self):
  p,_=plan_fixture();ledger=type('L',(),{'id':'6'*64,'plan':p})()
  class Cur:
   rows=[]
   def execute(self,*args):pass
   def fetchall(self):return self.rows
  cur=Cur()
  with self.assertRaises(PermissionError):d.admitted_materialization(cur,ledger,'materialize_successor')
  cur.rows=[('INTENT',1,'c'*64)];d.admitted_materialization(cur,ledger,'materialize_successor')
  cur.rows=[('ACK',1,'0'*64),('INTENT',1,'c'*64)]
  with self.assertRaises(PermissionError):d.admitted_materialization(cur,ledger,'materialize_successor')
 def test_default_off_before_any_dependency_access(self):
  with self.assertRaises(PermissionError):d.materialize_successor(ledger=None,env={},old_wiring=None,bridge=None)
  with self.assertRaises(PermissionError):d.materialize_activation(ledger=None,new_wiring=None,bridge=None)
if __name__=='__main__':unittest.main()
