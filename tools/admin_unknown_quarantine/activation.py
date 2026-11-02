"""LOCAL activation of an already-audited DISTINCT successor; default OFF.

No DDL/grant provisioning, OAuth exchange, worker startup, fake heartbeat or
claim reset. Real custodian.run must own readiness. START uses the existing
operator session+CSRF endpoint exactly once through the concrete bridge.
"""
import hashlib,re,secrets
from datetime import datetime,timedelta,timezone
from pathlib import Path
import closed_successor as c
from transaction_guard import require_transactional
s=c.s;require=s.require

def implementation_digest():
 return s.f.sha({'activation.py':hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),'successor':c.implementation_digest()})

def identity(cur):
 c.owner_identity(cur)

def grant(cur,authority_id):
 identity(cur)
 require(type(authority_id) is str and re.fullmatch('[0-9a-f]{64}',authority_id))
 cur.execute("SELECT payload,approved_by,valid_until,revoked FROM nexus_admin_recovery_v1.authorities WHERE purpose='ACTIVATE_SUCCESSOR_AND_START' AND authority_id=%s FOR SHARE",(authority_id,));row=cur.fetchone()
 require(row is not None and cur.fetchone() is None and row[3] is False)
 g,actor,deadline,_=row
 require(type(g) is dict and set(g)=={'action','component_sha256','successor_id','successor_audit_sha256','group','run','generation','custodian','policy_preimage_sha256','operations','render_owner','worker_service','web_service'})
 require(g['action']=='ACTIVATE_SUCCESSOR_AND_START' and g['component_sha256']==implementation_digest())
 require(authority_id not in (g['successor_id'],g['custodian']))
 require(type(actor) is str and actor and type(g['generation']) is int and g['generation']>1)
 require(all(type(g[k]) is str and re.fullmatch('[0-9a-f]{64}',g[k]) for k in ('successor_id','successor_audit_sha256','group','custodian','policy_preimage_sha256')))
 require(type(g['operations']) is dict and set(g['operations'])=={'create','cancel','reschedule'} and g['operations']['create'] is True and all(type(v) is bool for v in g['operations'].values()))
 cur.execute('SELECT clock_timestamp()');now=cur.fetchone()[0];require(now<deadline)
 return g,actor,deadline

def lineage(cur,g,wiring):
 require(wiring.run_id==g['run'] and wiring.read_hash.hex()==g['group'] and wiring.custodian_nonce==g['custodian'])
 cur.execute("SELECT to_jsonb(a) FROM nexus_admin_recovery_v1.audit a WHERE purpose='SUCCEED_CLOSED_ONLY' AND phase='successor' AND authority_id=%s FOR SHARE",(g['successor_id'],));row=cur.fetchone();require(row is not None and cur.fetchone() is None and s.f.sha(row[0])==g['successor_audit_sha256']);audit=row[0]
 require(audit['after_fence']['run_id']==g['run'] and audit['after_fence']['generation']==g['generation'] and audit['after_fence']['custodian_nonce']==g['custodian'] and audit['before_fence']['state']=='CLOSED')
 cur.execute("SELECT payload,revoked FROM nexus_admin_recovery_v1.authorities WHERE purpose='SUCCEED_CLOSED_ONLY' AND authority_id=%s FOR SHARE",(g['successor_id'],));r=cur.fetchone();require(r is not None and r[1] is False)
 packet=r[0]['packet'];require(s.f.sha(packet)==audit['packet_sha256'])
 require(all(not g['operations'][op] or packet['finite']['operations'][op] is True for op in g['operations']))
 cur.execute('SELECT to_jsonb(a) FROM nexus_pilot_refresh_v1.private_approvals a WHERE group_id=%s ORDER BY run_id,custodian_nonce',(wiring.read_hash,));approvals=[v[0] for v in cur.fetchall()]
 s.verify_closure(cur,packet,approvals)
 return packet

def observe(bridge,g,*,running=False,ready_config=False,web_enabled=None):
 from authenticated_bridge import AuthenticatedBridge
 require(type(bridge) is AuthenticatedBridge)
 now=datetime.now(timezone.utc)
 service=bridge.fetch_service(g['worker_service'])
 require(service['account_id']==g['render_owner'] and service['service']['id']==g['worker_service'])
 require(service['fetched_at']<=datetime.now(timezone.utc)<service['fetched_at']+timedelta(seconds=30))
 require(service['service']['suspended']==('not_suspended' if ready_config else 'suspended'))
 web=bridge.fetch_service(g['web_service'])
 require(web['account_id']==g['render_owner'] and web['service']['id']==g['web_service'] and web['service']['suspended']=='not_suspended')
 require(web['fetched_at']<=datetime.now(timezone.utc)<web['fetched_at']+timedelta(seconds=30))
 r=bridge.fetch_runtime_state(g['web_service'])
 require(r['protocol_version']==1 and r['service_id']==g['web_service'] and r['code_sha']==s.CODE)
 require(r['observed_at']<=datetime.now(timezone.utc)<r['observed_at']+timedelta(seconds=30))
 require(r['supervisor_running'] is running)
 enabled=ready_config if web_enabled is None else web_enabled
 require(type(enabled) is bool and (not running or enabled))
 require(r['supervisor_enabled'] is enabled and r['refresh_enabled'] is True and r['admission_configured'] is True and r['run_id']==g['run'])
 if running:require(r['admission_enabled'] is True)
 require(r['cancel_enabled'] is (g['operations']['cancel'] if enabled else False) and r['reschedule_enabled'] is (g['operations']['reschedule'] if enabled else False))
 return r

def connect_owned(connect):
 candidate=connect();require_transactional(candidate,idle=True);return candidate

def consume(connect,bridge,authority_id,phase):
 con=connect_owned(connect);committing=False
 try:
  with con.cursor() as cur:
   cur.execute("SET LOCAL lock_timeout='2s';SET LOCAL statement_timeout='10s'")
   approved=grant(cur,authority_id);g=approved[0]
   observe(bridge,g,ready_config=phase=='start')
   cur.execute("INSERT INTO nexus_admin_recovery_v1.attempts(authority_id,purpose,phase,group_id,run_id,consumed_at) VALUES(%s,'ACTIVATE_SUCCESSOR_AND_START',%s,%s,%s,clock_timestamp()) RETURNING authority_id",(authority_id,phase,bytes.fromhex(g['group']),g['run']));require(cur.fetchone()==(authority_id,) and cur.fetchone() is None)
   require(grant(cur,authority_id)==approved)
  committing=True;con.commit();return approved
 except BaseException:
  if not committing:con.rollback()
  raise
 finally:con.close()

def validate_new_fence(cur,g,wiring,*,ready,allow_inflight=False,before_start=True):
 cur.execute('SELECT generation,state,owner_nonce,maintenance_until,authority_until,refresh_ready_until,custodian_nonce FROM nexus_pilot_refresh_v1.fences WHERE group_id=%s AND run_id=%s FOR UPDATE NOWAIT',(wiring.read_hash,g['run']));row=cur.fetchone();require(row is not None and cur.fetchone() is None)
 cur.execute('SELECT opens_at,closes_at,active_run_id FROM public.nexus_family_pilot_window WHERE clinic_id=%s',(wiring.reader.fields['clinic_id'],));window=cur.fetchone()
 cur.execute('SELECT clock_timestamp()');now=cur.fetchone()[0]
 require(type(row[0]) is int and (row[0]>=g['generation'] if ready else row[0]==g['generation']) and row[1:4]==('RUNNING',None,None) and row[6]==g['custodian'])
 require(type(before_start) is bool and window is not None and window[2]==g['run'] and window[0]<window[1] and row[4]==window[1])
 require(now<(window[0] if before_start else window[1]))
 require((row[5] is not None and now<row[5]<=min(now+timedelta(seconds=30),row[4])) if ready else row[5] is None)
 cur.execute('SELECT NOT EXISTS(SELECT 1 FROM nexus_pilot_refresh_v1.operations WHERE group_id=%s'+(' AND generation<>%s' if allow_inflight else '')+')', (wiring.read_hash,row[0]) if allow_inflight else (wiring.read_hash,));require(cur.fetchone()==(True,))
 cur.execute('SELECT execution_claim_nonce,execution_claimed_at,revoked FROM nexus_pilot_refresh_v1.private_approvals WHERE group_id=%s AND run_id=%s AND custodian_nonce=%s FOR SHARE',(wiring.read_hash,g['run'],g['custodian']));claim=cur.fetchone();require(claim is not None and claim[2] is False)
 if ready:require(type(claim[0]) is str and re.fullmatch('[0-9a-f]{64}',claim[0]) and claim[0]!=g['custodian'] and claim[1] is not None)
 else:require(claim[:2]==(None,None))
 return row,claim

def policy_row(cur,wiring):
 cur.execute('SELECT '+s.f.COLS['write']+' FROM nexus_google_write_policy_v1.policies WHERE binding_hash=%s FOR UPDATE NOWAIT',(wiring.policy_hash,));row=cur.fetchone();require(row is not None and cur.fetchone() is None);return row

def audit(cur,authority_id,phase,result,successor_id):
 cur.execute("INSERT INTO nexus_admin_recovery_v1.audit(authority_id,purpose,phase,successor_id,result,recorded_at) VALUES(%s,'ACTIVATE_SUCCESSOR_AND_START',%s,%s,%s::jsonb,clock_timestamp())",(authority_id,phase,successor_id,s.f.encode(result).decode()))

def activate_policies_once(*,connect,env,new_wiring,bridge,authority_id,execute=False):
 require(execute is True)
 from concrete_wiring import PrivateRuntimeWiring
 require(type(new_wiring) is PrivateRuntimeWiring)
 con=None;committing=False;phase='consume_policy_authority'
 try:
  approved=consume(connect,bridge,authority_id,'policy');g=approved[0];require(approved[1]==new_wiring.approved_by)
  con=connect_owned(connect);phase='policy_cas'
  with con.cursor() as cur:
   cur.execute("SET LOCAL lock_timeout='2s';SET LOCAL statement_timeout='10s'")
   require(grant(cur,authority_id)==approved);packet=lineage(cur,g,new_wiring)
   c.lock_historical_scope(cur,new_wiring,packet,g['successor_id'])
   validate_new_fence(cur,g,new_wiring,ready=False)
   old=policy_row(cur,new_wiring);require(s.f.sha(old)==g['policy_preimage_sha256'] and old[4] is False and old[6:8]==(False,False))
   from historical_snapshot import read_snapshot
   historical=read_snapshot(new_wiring,cur,secrets.token_hex(32))
   cur.execute('SELECT clock_timestamp()');now=cur.fetchone()[0]
   require(all(v.expires_at>now+timedelta(seconds=120) and v.lock_absent is True for v in (historical.read,historical.write)))
   new_wiring.live_check.inspect_journals(cur);observe(bridge,g)
   ops=g['operations']
   cur.execute('UPDATE nexus_google_write_policy_v1.policies SET create_authorized=%s,cancel_authorized=%s,reschedule_authorized=%s WHERE binding_hash=%s AND revision=%s AND create_authorized=FALSE AND cancel_authorized=FALSE AND reschedule_authorized=FALSE RETURNING revision',(ops['create'],ops['cancel'],ops['reschedule'],new_wiring.policy_hash,old[0]));v=cur.fetchone();require(v is not None and v[0]>old[0] and cur.fetchone() is None)
   after=policy_row(cur,new_wiring);expected=list(old);expected[0]=v[0];expected[4]=ops['create'];expected[6]=ops['cancel'];expected[7]=ops['reschedule'];require(after==tuple(expected))
   # Reuse actual source62 approval/config/AEAD checks after deliberate policy CAS.
   a=new_wiring._approval(cur,secrets.token_hex(32));require(new_wiring.verify_current(cur,a) is True)
   result=dict(run=g['run'],generation=g['generation'],policy_sha256=s.f.sha(after),policy_postimage=s.canonical(after),successor_id=g['successor_id'],ready=False,supervisor_started=False)
   audit(cur,authority_id,'policy',result,g['successor_id']);observe(bridge,g);require(grant(cur,authority_id)==approved)
  phase='commit';committing=True;con.commit();con.close();con=None
  phase='policy_readback';con=connect_owned(connect)
  with con.cursor() as cur:
   identity(cur);lineage(cur,g,new_wiring);require(policy_row(cur,new_wiring)==after)
   cur.execute("SELECT result FROM nexus_admin_recovery_v1.audit WHERE purpose='ACTIVATE_SUCCESSOR_AND_START' AND authority_id=%s AND phase='policy'",(authority_id,));require(cur.fetchone()==(result,))
   validate_new_fence(cur,g,new_wiring,ready=False);observe(bridge,g)
  con.rollback();return dict(status='POLICIES_ENABLED_WAIT_LEGITIMATE_CUSTODIAN',ready=False,retry_allowed=False)
 except BaseException:
  if con is not None and not committing:con.rollback()
  return dict(status='HELD_UNCERTAIN_NO_RETRY' if committing or phase=='consume_policy_authority' else 'HELD_REJECTED_NO_RETRY',phase=phase,ready=False)
 finally:
  if con is not None:con.close()

def verify_ready_once(*,connect,new_wiring,bridge,authority_id,supervisor_running=False,web_enabled=True):
 """Read actual existing custodian heartbeat, never set it or consume its claim."""
 from concrete_wiring import PrivateRuntimeWiring
 require(type(new_wiring) is PrivateRuntimeWiring)
 con=connect_owned(connect)
 try:
  with con.cursor() as cur:
   approved=grant(cur,authority_id);g=approved[0];require(approved[1]==new_wiring.approved_by);packet=lineage(cur,g,new_wiring)
   fence,current_claim=validate_new_fence(cur,g,new_wiring,ready=True,allow_inflight=supervisor_running,before_start=not supervisor_running)
   require(current_claim[0] not in (packet['closure']['old_claim'],packet['old_fence']['owner_nonce'],packet['old_fence']['custodian_nonce'],packet['closure']['reconciliation_id'],authority_id,g['successor_id']))
   cur.execute("SELECT result FROM nexus_admin_recovery_v1.audit WHERE purpose='ACTIVATE_SUCCESSOR_AND_START' AND authority_id=%s AND phase='policy'",(authority_id,));row=cur.fetchone();require(row is not None and row[0]['run']==g['run'])
   current=s.canonical(policy_row(cur,new_wiring));baseline=row[0]['policy_postimage']
   require(s.f.sha(baseline)==row[0]['policy_sha256'] and current[0]>=baseline[0] and current[1:]==baseline[1:])
   a=new_wiring._approval(cur,secrets.token_hex(32));require(new_wiring.verify_current(cur,a) is True)
   observe(bridge,g,running=supervisor_running,ready_config=True,web_enabled=web_enabled);require(grant(cur,authority_id)==approved)
   return dict(authority=g,generation=fence[0],claim_nonce=current_claim[0])
 finally:con.rollback();con.close()

def start_supervisor_once(*,connect,new_wiring,bridge,authority_id,csrf_token,execute=False):
 require(execute is True)
 phase='ready_check';http_started=False
 try:
  ready=verify_ready_once(connect=connect,new_wiring=new_wiring,bridge=bridge,authority_id=authority_id);g=ready['authority']
  phase='consume_start_authority';approved=consume(connect,bridge,authority_id,'start')
  require(approved[0]==g)
  ready2=verify_ready_once(connect=connect,new_wiring=new_wiring,bridge=bridge,authority_id=authority_id);require(ready2==ready)
  phase='official_start';http_started=True
  response=bridge.start_supervisor(csrf_token=csrf_token,execute=True)
  require(type(response) is dict and response=={'supervisor_active':True})
  phase='start_readback';post=verify_ready_once(connect=connect,new_wiring=new_wiring,bridge=bridge,authority_id=authority_id,supervisor_running=True);require(post['authority']==g and post['claim_nonce']==ready['claim_nonce'] and post['generation']>=ready['generation'])
  con=connect_owned(connect)
  try:
   with con.cursor() as cur:
    require(grant(cur,authority_id)==approved)
    audit(cur,authority_id,'start',dict(run=g['run'],generation=ready['generation'],execution_claim_nonce=ready['claim_nonce'],supervisor_started=True,source='existing_authenticated_csrf_start'),g['successor_id'])
   con.commit()
  finally:con.close()
  return dict(status='SUPERVISOR_STARTED_VERIFIED',ready=True,retry_allowed=False)
 except BaseException:
  return dict(status='HELD_START_UNCERTAIN_NO_RETRY' if http_started else 'HELD_REJECTED_NO_RETRY',phase=phase,ready=False)


def verify_pipeline_window(*,connect,new_wiring,authority_id,start_before,stop_by):
 """Read-only plan/window binding before activation or worker launch.

 Execution authority remains fresh here; cleanup/stop has its own separately
 approved authority and deadline. This check never extends either authorization.
 It allows a tighter plan horizon, never START after T0 or cleanup after T1.
 """
 from concrete_wiring import PrivateRuntimeWiring
 require(type(new_wiring) is PrivateRuntimeWiring)
 def aware(value):
  value=s.f.instant(value) if type(value) is str else value
  require(type(value) is datetime and value.tzinfo is not None and value.utcoffset()==timedelta(0))
  return value
 start_before,stop_by=aware(start_before),aware(stop_by)
 con=connect_owned(connect)
 try:
  with con.cursor() as cur:
   approved=grant(cur,authority_id);g=approved[0]
   require(approved[1]==new_wiring.approved_by)
   packet=lineage(cur,g,new_wiring);t0=s.f.instant(packet['finite']['T0']);t1=s.f.instant(packet['finite']['T1'])
   cur.execute('SELECT opens_at,closes_at,active_run_id FROM public.nexus_family_pilot_window WHERE clinic_id=%s',(new_wiring.reader.fields['clinic_id'],))
   require(cur.fetchone()==(t0,t1,g['run']))
   cur.execute('SELECT run_opens_at,run_closes_at,revoked FROM nexus_pilot_refresh_v1.private_approvals WHERE group_id=%s AND run_id=%s AND custodian_nonce=%s',(new_wiring.read_hash,g['run'],g['custodian']))
   require(cur.fetchone()==(t0,t1,False))
   cur.execute('SELECT clock_timestamp()');now=cur.fetchone()[0]
   require(now<start_before<=min(t0,approved[2]) and t0<t1 and start_before<stop_by<=t1)
   require(grant(cur,authority_id)==approved)
   return dict(run=g['run'],T0=t0.isoformat(),T1=t1.isoformat(),start_before=start_before.isoformat(),stop_by=stop_by.isoformat(),cleanup_authority_checked=False)
 finally:con.rollback();con.close()
