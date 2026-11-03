"""LOCAL unexecuted administrative successor. No CLI, env discovery or retry.

All dependencies are injected by trusted owner infrastructure. No provider writes,
Google operation, grant creation or schema execution. Database authority rows must
be separately provisioned after explicit user authorization. This stages a NEW
context with CREATE/CANCEL/RESCHEDULE false; it does not start operations.
"""
import hashlib,json,re
from pathlib import Path
from datetime import datetime,timedelta,timezone
import closed_stage as s
from transaction_guard import require_transactional
require=s.require

def implementation_digest():
 root=Path(__file__).parent
 return s.f.sha({name:hashlib.sha256((root/name).read_bytes()).hexdigest() for name in
  ('closed_successor.py','closed_stage.py','finite_authorities.py','recover.py','policy_pin.json','transaction_guard.py')})

def create_disabled_target(packet):
 """Mode is derived from the exact signed/audited target, never caller override."""
 p=packet['finite']
 return (p['code_sha'],p['implementation_sha256'])==(s.f.CREATE_OFF_CODE,s.f.CREATE_OFF_DIGEST)

def validate_historical_expiry(historical,now,packet):
 # Historical AEAD/binding/custody checks remain mandatory in read_snapshot.
 # Expired access is the reason for a fresh, CREATE-off maintenance context.
 # This cannot authorize CREATE or skip the new context's own refresh guards.
 s.validate_successor(packet,now,create_disabled_target=create_disabled_target(packet))
 if not create_disabled_target(packet):
  require(historical.read.expires_at>now+timedelta(seconds=120) and historical.write.expires_at>now+timedelta(seconds=120))

def owner_identity(cur):
 s.f.identity(cur,False)
 for table in ('authorities','attempts','audit'):
  cur.execute("SELECT c.relowner=(SELECT oid FROM pg_roles WHERE rolname=current_user),has_table_privilege(%s,c.oid,'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER'),has_any_column_privilege(%s,c.oid,'SELECT,INSERT,UPDATE,REFERENCES') FROM pg_class c WHERE c.oid=%s::regclass",(s.recovery.ROLE,s.recovery.ROLE,'nexus_admin_recovery_v1.'+table))
  require(cur.fetchone()==(True,False,False))

def read_grant(cur,authority_id):
 owner_identity(cur)
 cur.execute("SELECT payload,approved_by,valid_until,revoked FROM nexus_admin_recovery_v1.authorities WHERE purpose='SUCCEED_CLOSED_ONLY' AND authority_id=%s FOR SHARE",(authority_id,))
 row=cur.fetchone();require(row is not None and cur.fetchone() is None and row[3] is False)
 p,actor,deadline,_=row
 require(type(p) is dict and set(p)=={'action','packet','component_sha256','render_owner','worker_service','web_service'})
 require(p['action']=='SUCCEED_CLOSED_ONLY' and p['component_sha256']==implementation_digest())
 require(type(actor) is str and actor==p['packet']['finite']['approved_by'])
 cur.execute('SELECT clock_timestamp()');now=cur.fetchone()[0]
 require(now<deadline);s.validate_successor(p['packet'],now,create_disabled_target=create_disabled_target(p['packet']))
 old=p['packet']['old_fence'];closure=p['packet']['closure']
 require(authority_id not in (old['owner_nonce'],old['custodian_nonce'],closure['old_claim'],closure['reconciliation_id'],p['packet']['finite']['custodian_nonce']))
 return p,actor,deadline

def observe_backend(bridge,g):
 """Concrete authenticated HTTP bridge only; process state, no second DB locks."""
 from authenticated_bridge import AuthenticatedBridge
 require(type(bridge) is AuthenticatedBridge)
 for service in (g['worker_service'],g['web_service']):
  r=bridge.fetch_service(service);now=datetime.now(timezone.utc)
  require(r['account_id']==g['render_owner'] and r['service']['id']==service)
  require(r['fetched_at']<=now<r['fetched_at']+timedelta(seconds=30))
  if service==g['worker_service']:require(r['service']['suspended']=='suspended')
 r=bridge.fetch_runtime_state(g['web_service']);now=datetime.now(timezone.utc)
 require(r['protocol_version']==1 and r['service_id']==g['web_service'] and r['code_sha']==s.CODE)
 require(all(r[k] is False for k in ('supervisor_running','supervisor_enabled','refresh_enabled','cancel_enabled','reschedule_enabled')))
 require(r['observed_at']<=now<r['observed_at']+timedelta(seconds=30))
 packet=g['packet'];ref=packet['external_evidence'];archive=bridge.read_verified_archive(ref)
 require(archive['sha256']==ref and archive['kind']=='CLOSED_SUCCESSOR_PREIMAGE')
 require(archive['group']==packet['old_fence']['group_id'] and archive['run']==packet['old_run'])
 require(archive['bundle_sha256']==s.f.sha(s.archive_bundle(packet)))
 return s.f.sha({'services':(g['worker_service'],g['web_service']),'archive':ref})

def snapshot(cur,env,packet):
 _,fields,_,_,_,_,ids,group=s.f.dependencies(env)
 fence,approvals,history=s.read_old_metadata(cur,group,fields['clinic_id'],locking=False)
 return dict(fence=fence,approvals_sha256=s.f.sha(approvals),history_sha256=s.f.sha(history),policies_sha256=s.f.sha(s.read_policies(cur)),protected_rows_sha256=s.f.sha(s.f.capture(cur,ids)))

def apply_once(*,connect,env,wiring,bridge,authority_id,execute=False):
 """Consume fresh owner authority in DB, then one transactional succession.

Known ACK and independent exact readback are required. Consumed attempts are never
retried even on rollback or lost ACK. Callers must not provision a replacement ID
merely to replay a failed/uncertain target tuple (DB UNIQUE also prohibits this).
"""
 require(execute is True)
 require(type(authority_id) is str and re.fullmatch('[0-9a-f]{64}',authority_id))
 from concrete_wiring import PrivateRuntimeWiring
 from authenticated_bridge import AuthenticatedBridge
 require(type(wiring) is PrivateRuntimeWiring and type(bridge) is AuthenticatedBridge)
 s.recovery.source_check();conn=None;commit_started=False;phase='consume_authority'
 try:
  candidate=connect();require_transactional(candidate,idle=True);conn=candidate
  with conn.cursor() as cur:
   cur.execute("SET LOCAL lock_timeout='2s'; SET LOCAL statement_timeout='10s'")
   grant=read_grant(cur,authority_id);g=grant[0];packet=g['packet'];old=packet['old_fence']
   observe_backend(bridge,g)
   cur.execute("INSERT INTO nexus_admin_recovery_v1.attempts(authority_id,purpose,phase,group_id,old_run,old_generation,new_run,packet_sha256,consumed_at) VALUES(%s,'SUCCEED_CLOSED_ONLY','successor',%s,%s,%s,%s,%s,clock_timestamp()) RETURNING authority_id",(authority_id,bytes.fromhex(old['group_id']),old['run_id'],old['generation'],packet['new_run'],s.f.sha(packet)))
   require(cur.fetchone()==(authority_id,) and cur.fetchone() is None)
   require(read_grant(cur,authority_id)==grant)
  commit_started=True;conn.commit();conn.close();conn=None;commit_started=False
  phase='stage_successor';candidate=connect();require_transactional(candidate,idle=True);conn=candidate
  with conn.cursor() as cur:
   require(read_grant(cur,authority_id)==grant)
   # Original historical credentials are decrypted/AEAD/binding/scope checked
   # inside this transaction. No exchange or refresh. Stage below locks the same
   # target; the exclusive barriers acquired first prevent credential races.
   cur.execute("SET LOCAL lock_timeout='2s'; SET LOCAL statement_timeout='10s'")
   lock_historical_scope(cur,wiring,packet,authority_id)
   from historical_snapshot import read_snapshot
   require(wiring.read_hash.hex()==old['group_id'] and wiring.run_id==old['run_id'] and wiring.custodian_nonce==old['custodian_nonce'])
   historical=read_snapshot(wiring,cur,old['owner_nonce'])
   cur.execute('SELECT clock_timestamp()');now=cur.fetchone()[0]
   validate_historical_expiry(historical,now,packet)
   observe_backend(bridge,g)
   result=s.stage(cur,env,packet,create_disabled_target=create_disabled_target(packet))
   after=snapshot(cur,env,packet)
   require(after['fence']==s.planned_fence(packet))
   cur.execute("INSERT INTO nexus_admin_recovery_v1.audit(authority_id,purpose,phase,closure_id,before_fence,after_fence,packet_sha256,result,recorded_at) VALUES(%s,'SUCCEED_CLOSED_ONLY','successor',%s,%s::jsonb,%s::jsonb,%s,%s::jsonb,clock_timestamp())",(authority_id,packet['closure']['reconciliation_id'],s.f.encode(old).decode(),s.f.encode(after['fence']).decode(),s.f.sha(packet),s.f.encode(dict(result=result,postimage=after)).decode()))
   observe_backend(bridge,g);require(read_grant(cur,authority_id)==grant)
  phase='commit';commit_started=True;conn.commit();conn.close();conn=None
  phase='independent_readback';candidate=connect();require_transactional(candidate,idle=True);conn=candidate
  with conn.cursor() as cur:
   owner_identity(cur);require(snapshot(cur,env,packet)==after)
   cur.execute("SELECT closure_id,before_fence,after_fence,packet_sha256,result FROM nexus_admin_recovery_v1.audit WHERE purpose='SUCCEED_CLOSED_ONLY' AND phase='successor' AND authority_id=%s",(authority_id,))
   require(cur.fetchone()==(packet['closure']['reconciliation_id'],old,after['fence'],s.f.sha(packet),dict(result=result,postimage=after)) and cur.fetchone() is None)
   _,fields,_,_,_,_,_,group=s.f.dependencies(env)
   _,approvals,_=s.read_old_metadata(cur,group,fields['clinic_id'],locking=False)
   s.verify_closure(cur,packet,approvals)
   observe_backend(bridge,g)
  conn.rollback()
  return dict(status='SUCCESSOR_STAGED_BLOCKED',ready=False,create_enabled=False,provider_write=False,retry_allowed=False)
 except BaseException:
  if conn is not None and not commit_started:
   try:conn.rollback()
   except Exception:return dict(status='HELD_ROLLBACK_UNCONFIRMED_NO_RETRY',phase=phase,ready=False)
  return dict(status='HELD_UNCERTAIN_NO_RETRY' if commit_started else 'HELD_REJECTED_NO_RETRY',phase=phase,ready=False)
 finally:
  if conn is not None:conn.close()


def lock_historical_scope(cur,wiring,packet,authority_id):
    """Target rows before any historical decode; only absent marker SHARE barriers."""
    from nexus_adaptacao.google_occupancy_identity import occupancy_lock_key,SHARED_OCCUPANCY_LOCK_SQL
    from nexus_adaptacao.google_oauth_pg_storage import _digest
    fields=wiring.reader.fields;store=wiring.kwargs['store'];deps=wiring.kwargs['deps'];payload=wiring.kwargs['payload']
    cur.execute(SHARED_OCCUPANCY_LOCK_SQL,(occupancy_lock_key(fields['clinic_id'],fields['professional_id']),))
    sf=dict(fields,service_id='consulta-piloto')
    sh=store._index('operator-pilot-scope-v1',[sf[k] for k in ('operator_id','clinic_id','calendar_id','google_account','service_id','professional_id','unit_id')])
    ch=store._index('approved-service-config-v1',[sf[k] for k in ('clinic_id','calendar_id','service_id','professional_id','unit_id')])
    subject=store._index('subject',['https://accounts.google.com',fields['google_account']])
    rh=_digest(deps.index_key,'calendar-read-policy-binding',[payload[k] for k in ('operator_id','clinic_id','calendar_id','google_account')])
    targets=(('nexus_pilot_refresh_v1.fences','group_id',wiring.read_hash),('nexus_oauth_v1.tokens','binding_hash',wiring.read_hash),('nexus_google_write_oauth_v1.credentials','binding_hash',wiring.write_hash),('nexus_google_write_policy_v1.policies','binding_hash',wiring.policy_hash),('nexus_calendar_policy_v1.policies','binding_hash',rh),('nexus_operator_v1.principals','subject_hash',subject),('nexus_operator_pilot_scope_v1.scopes','binding_hash',sh),('nexus_approved_service_config_v1.heads','binding_hash',ch),('public.nexus_family_pilot_window','clinic_id',fields['clinic_id']))
    for table,column,value in targets:
        cur.execute('SELECT 1 FROM '+table+' WHERE '+column+'=%s FOR UPDATE NOWAIT',(value,));require(cur.fetchone()==(1,) and cur.fetchone() is None)
    cur.execute('SELECT 1 FROM nexus_approved_service_config_v1.revisions r JOIN nexus_approved_service_config_v1.heads h ON (r.binding_hash,r.revision)=(h.binding_hash,h.revision) WHERE h.binding_hash=%s FOR SHARE OF r NOWAIT',(ch,));require(cur.fetchone()==(1,) and cur.fetchone() is None)
    cur.execute('SELECT 1 FROM nexus_pilot_refresh_v1.private_approvals WHERE group_id=%s AND run_id=%s AND custodian_nonce=%s FOR UPDATE NOWAIT',(wiring.read_hash,wiring.run_id,wiring.custodian_nonce));require(cur.fetchone()==(1,) and cur.fetchone() is None)
    cur.execute('SELECT 1 FROM public.nexus_family_pilot_window_history WHERE clinic_id=%s AND run_id=%s FOR SHARE NOWAIT',(fields['clinic_id'],wiring.run_id));require(cur.fetchone()==(1,) and cur.fetchone() is None)
    for table in ('authorities','attempts'):
        cur.execute("SELECT 1 FROM nexus_admin_recovery_v1."+table+" WHERE purpose='SUCCEED_CLOSED_ONLY' AND authority_id=%s"+(" AND phase='successor'" if table=='attempts' else '')+" FOR UPDATE NOWAIT",(authority_id,));require(cur.fetchone()==(1,) and cur.fetchone() is None)
    cur.execute('LOCK TABLE nexus_oauth_v1.enrollment_locks,nexus_google_write_oauth_v1.credential_locks IN SHARE MODE NOWAIT')
