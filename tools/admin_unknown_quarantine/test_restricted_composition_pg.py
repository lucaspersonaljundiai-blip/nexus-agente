"""UNEXECUTED full administrative call path, disposable PG only.
Real runner, ledger, materializer, apply_once, archive, HTTP response validation.
HTTP observations are synthetic; TargetCursor retains existing local TLS/DB
transport substitutions. This does NOT prove production custody or Google refresh.
"""
import copy,json,os,tempfile,unittest
from datetime import datetime,timedelta,timezone
from pathlib import Path
from test_restricted_transition_pg import RestrictedTransitionPG
from pipeline_ledger import PipelineLedger,digest
from authenticated_bridge import AuthenticatedBridge,PrivateArchive
import deterministic_authorities as d
import restricted_recovery_runner as runner
import recovery_pipeline

ENABLED=os.environ.get('NEXUS_RESTRICTED_COMPOSITION_PG')=='local-disposable-materializer-apply-only'
@unittest.skipUnless(ENABLED,'Full composition opt-in absent; no socket attempted')
class CompositionPG(RestrictedTransitionPG):
 def composition(self,lose_ack=False):
  packet=copy.deepcopy(self.packet);packet.pop('external_evidence');packet['closure']={k:packet['closure'][k] for k in ('reconciliation_id','old_claim')}
  deadline=(datetime.now(timezone.utc)+timedelta(seconds=90)).isoformat()
  successor=dict(authority_id='8'*64,approved_by=packet['finite']['approved_by'],valid_until=deadline,component_sha256=d.c.implementation_digest(),packet_template=packet,render_owner='fixture-owner',worker_service='srv-worker',web_service='srv-web')
  activation=dict(authority_id='7'*64,approved_by=successor['approved_by'],valid_until=deadline,component_sha256=d.a.implementation_digest(),operations=dict(create=False,cancel=False,reschedule=False))
  manifest=dict(run_id=packet['new_run'],custodian_nonce=packet['finite']['custodian_nonce'],approved_by=successor['approved_by'],code_hash=packet['finite']['implementation_sha256'],deployment_ref=packet['finite']['deployment_ref'])
  plan=dict(close_id=self.rid,successor_id=successor['authority_id'],activation_id=activation['authority_id'],old_run=packet['old_run'],new_run=packet['new_run'],child_authority_templates=dict(purpose='MATERIALIZE_PLANNED_RECOVERY_CHILDREN',implementation_sha256=d.implementation_digest(),allow_successor_authority=True,allow_activation_authority=False,successor=successor,activation=activation),actions={'worker_manifest':{'service':'srv-worker','value':json.dumps(manifest)},'web_run':{'service':'srv-web','value':packet['new_run']},'web_cancel_activate':{'value':'0'},'web_reschedule_activate':{'value':'0'}},order=['close','materialize_successor','successor'],step_digests={'close':digest({'close':self.rid}),'materialize_successor':digest(successor),'successor':digest({'authority':successor['authority_id']})})
  d.templates(plan)
  code=recovery_pipeline.implementation_digest();pid='6'*64
  # Fixture imports genuine CLOSE outcome produced by base.setUp. The production
  # runner never creates this authority/ACK and verifies both before continuation.
  with self.legacy.owner() as con:
   con.execute("INSERT INTO nexus_admin_recovery_v1.authorities(authority_id,purpose,payload,approved_by,valid_until,group_id,old_run,new_run) VALUES(%s,'RECOVER_AND_START_DISTINCT_CONTEXT',%s::jsonb,%s,%s,%s,%s,%s)",(pid,json.dumps(dict(action='RECOVER_AND_START_DISTINCT_CONTEXT',plan=plan,implementation_sha256=code)),successor['approved_by'],deadline,self.fixture.group,packet['old_run'],packet['new_run']))
   con.execute("INSERT INTO nexus_admin_recovery_v1.attempts(authority_id,purpose,phase,ordinal,request_sha256,consumed_at) VALUES(%s,'RECOVER_AND_START_DISTINCT_CONTEXT','close',0,%s,clock_timestamp())",(pid,plan['step_digests']['close']))
   receipt=dict(status='CLOSED_QUARANTINED_NOT_OPERATIONAL',stage='closed_quarantined',operational=False,retry_allowed=False)
   con.execute("INSERT INTO nexus_admin_recovery_v1.audit(authority_id,purpose,phase,ordinal,payload_sha256,recorded_at) VALUES(%s,'RECOVER_AND_START_DISTINCT_CONTEXT','close',0,%s,clock_timestamp())",(pid,digest(receipt)))
  archive_dir=tempfile.TemporaryDirectory();self.addCleanup(archive_dir.cleanup);os.chmod(archive_dir.name,0o700)
  self.http_calls=[]
  def http_get(url,headers):
   self.http_calls.append(url)
   if url.startswith('https://api.render.com/v1/services/'):
    sid=url.rsplit('/',1)[1]
    return dict(id=sid,ownerId='fixture-owner',type='background_worker' if sid=='srv-worker' else 'web_service',suspended='suspended' if sid=='srv-worker' else 'not_suspended')
   self.assertEqual(url,'https://fixture.invalid/operator/pilot/admin-observation')
   return dict(protocol_version=1,service_id='srv-web',code_sha=d.s.CODE,supervisor_running=False,supervisor_enabled=False,refresh_enabled=False,cancel_enabled=False,reschedule_enabled=False,observed_at=datetime.now(timezone.utc).isoformat())
  bridge=AuthenticatedBridge(render_token='synthetic-only',render_owner='fixture-owner',worker_service='srv-worker',web_service='srv-web',web_origin='https://fixture.invalid',operator_cookie='synthetic-only',archive=PrivateArchive(archive_dir.name,owner_uid=os.getuid()),http_get=http_get)
  base_connect=self.connect
  # Lose ACK AFTER the real apply_once successor mutation commits. Real runner
  # receives HELD_UNCERTAIN, must not write success ACK or replay the effect.
  class Connection:
   def __init__(self,c):self.c=c;self.successor_mutation=False
   def __getattr__(self,k):return getattr(self.c,k)
   def cursor(self,*a,**kw):
    cur=self.c.cursor(*a,**kw);parent=self
    class Cursor:
     def __enter__(self):cur.__enter__();return self
     def __exit__(self,*args):return cur.__exit__(*args)
     def __getattr__(self,k):return getattr(cur,k)
     def execute(self,sql,args=None):
      if sql.startswith('INSERT INTO nexus_admin_recovery_v1.audit(') and "'SUCCEED_CLOSED_ONLY'" in sql:parent.successor_mutation=True
      return cur.execute(sql,args)
    return Cursor()
   def commit(self):
    self.c.commit()
    if lose_ack and self.successor_mutation:raise ConnectionError('Synthetic post-commit ACK loss')
  ledger=PipelineLedger(connect=lambda:Connection(base_connect()),owner=self.legacy.OWNER,runtime_role=d.s.recovery.ROLE,pipeline_id=pid,plan=plan,implementation_sha256=code,execute=True)
  out=runner.run(ledger=ledger,env=self.fixture.env,old_wiring=self.wiring,bridge=bridge,execute=True)
  with self.legacy.owner() as con:
   acks=con.execute("SELECT phase FROM nexus_admin_recovery_v1.audit WHERE authority_id=%s AND purpose='RECOVER_AND_START_DISTINCT_CONTEXT' ORDER BY ordinal",(pid,)).fetchall()
   run,state,ready=con.execute('SELECT run_id,state,refresh_ready_until FROM nexus_pilot_refresh_v1.fences').fetchone()
   self.assertEqual((run,state,ready),(packet['new_run'],'RUNNING',None))
   self.assertEqual(con.execute('SELECT create_authorized,cancel_authorized,reschedule_authorized FROM nexus_google_write_policy_v1.policies').fetchone(),(False,False,False))
  self.assertTrue(self.http_calls);self.assertEqual(len(list(Path(archive_dir.name).glob('*.json'))),1)
  if lose_ack:
   self.assertEqual(out['status'],'HELD_NO_RETRY');self.assertEqual(acks,[('close',),('materialize_successor',)])
   before=len(self.http_calls)
   replay=runner.run(ledger=ledger,env=self.fixture.env,old_wiring=self.wiring,bridge=bridge,execute=True)
   self.assertEqual(replay['status'],'HELD_NO_RETRY');self.assertEqual(len(self.http_calls),before)
  else:self.assertEqual(out,runner.SUCCESS);self.assertEqual(acks,[('close',),('materialize_successor',),('successor',)])
 def test_real_materializer_apply_and_blocked_finalization(self):self.composition()
 def test_committed_successor_ack_loss_blocks_forward_and_replay(self):self.composition(lose_ack=True)
def load_tests(loader,tests,pattern):
 return unittest.TestSuite(CompositionPG(n) for n in ('test_real_materializer_apply_and_blocked_finalization','test_committed_successor_ack_loss_blocks_forward_and_replay'))
if __name__=='__main__':unittest.main(verbosity=2)
