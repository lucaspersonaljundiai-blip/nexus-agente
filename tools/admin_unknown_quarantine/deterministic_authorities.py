"""LOCAL narrow materializers for a pre-approved recovery pipeline only.

No approval inferred from a boolean, an archive or a successful prior action.
The exact live owner-protected parent authority must explicitly authorize these
fixed child IDs/templates. Only post-ACK receipt hashes and the already-approved
postimage are derived. Runtime/tool confirmations remain independently required.
"""
import copy,hashlib,json,re
from pathlib import Path
from datetime import datetime,timezone
import closed_successor as c
import activation as a
from transaction_guard import require_transactional
s=c.s;require=s.require

def implementation_digest():return hashlib.sha256(Path(__file__).read_bytes()).hexdigest()

def templates(plan):
 t=plan['child_authority_templates']
 require(type(t) is dict and set(t)=={'purpose','implementation_sha256','allow_successor_authority','allow_activation_authority','successor','activation'})
 require(t['purpose']=='MATERIALIZE_PLANNED_RECOVERY_CHILDREN' and t['implementation_sha256']==implementation_digest())
 require(t['allow_successor_authority'] is True)
 x,y=t['successor'],t['activation']
 require(type(x) is dict and set(x)=={'authority_id','approved_by','valid_until','component_sha256','packet_template','render_owner','worker_service','web_service'})
 require(type(y) is dict and set(y)=={'authority_id','approved_by','valid_until','component_sha256','operations'})
 require(x['authority_id']==plan['successor_id'] and y['authority_id']==plan['activation_id'])
 require(x['component_sha256']==c.implementation_digest() and y['component_sha256']==a.implementation_digest())
 require(type(x['approved_by']) is str and x['approved_by']==y['approved_by'])
 p=x['packet_template']
 restricted=c.create_disabled_target(p)
 require(t['allow_activation_authority'] is (not restricted))
 if restricted:
  require(p['finite']['operations']=={'read':True,'create':False,'cancel':False,'reschedule':False,'refresh_read':True,'refresh_write':True} and all(type(v) is bool for v in p['finite']['operations'].values()))
  require(plan['order']==['close','materialize_successor','successor'])
  require(set(plan['step_digests'])==set(plan['order']))
 require(type(p) is dict and set(p)=={'finite','old_run','new_run','old_fence','old_approvals_sha256','old_history_sha256','old_policies_sha256','scope_config_preimage','closure'})
 require(p['old_run']==plan['old_run'] and p['new_run']==plan['new_run'] and p['old_fence']['state']=='CLOSED')
 require(type(p['closure']) is dict and set(p['closure'])=={'reconciliation_id','old_claim'} and p['closure']['reconciliation_id']==plan['close_id'])
 require(p['finite']['approved_by']==x['approved_by'])
 ids=(plan['close_id'],plan['successor_id'],plan['activation_id'],p['finite']['custodian_nonce'],p['old_fence']['owner_nonce'],p['old_fence']['custodian_nonce'],p['closure']['old_claim'])
 require(all(type(v) is str and re.fullmatch('[0-9a-f]{64}',v) for v in ids) and len(set(ids))==len(ids))
 require(type(y['operations']) is dict and set(y['operations'])=={'create','cancel','reschedule'} and y['operations']['create'] is (not restricted) and all(type(v) is bool for v in y['operations'].values()))
 require(all(not value or p['finite']['operations'][key] is True for key,value in y['operations'].items()))
 if restricted:require(all(value is False for value in y['operations'].values()))
 manifest=json.loads(plan['actions']['worker_manifest']['value'])
 require(all(manifest[k]==v for k,v in {'run_id':p['new_run'],'custodian_nonce':p['finite']['custodian_nonce'],'approved_by':p['finite']['approved_by'],'code_hash':p['finite']['implementation_sha256'],'deployment_ref':p['finite']['deployment_ref']}.items()))
 require(plan['actions']['worker_manifest']['service']==x['worker_service'] and plan['actions']['web_run']['service']==x['web_service'] and plan['actions']['web_run']['value']==p['new_run'])
 require(plan['actions']['web_cancel_activate']['value']==('1' if y['operations']['cancel'] else '0') and plan['actions']['web_reschedule_activate']['value']==('1' if y['operations']['reschedule'] else '0'))
 return x,y

def parent(cur,ledger):
 from pipeline_ledger import PipelineLedger
 from recovery_pipeline import implementation_digest as pipeline_digest
 require(type(ledger) is PipelineLedger and ledger.code==pipeline_digest())
 ledger._grant(cur)
 x,y=templates(ledger.plan)
 cur.execute("SELECT group_id,old_run,new_run,purpose,approved_by,valid_until,revoked FROM nexus_admin_recovery_v1.authorities WHERE purpose='RECOVER_AND_START_DISTINCT_CONTEXT' AND authority_id=%s FOR SHARE",(ledger.id,))
 row=cur.fetchone();require(row is not None and cur.fetchone() is None)
 require(tuple(row[:5])==(bytes.fromhex(x['packet_template']['old_fence']['group_id']),ledger.plan['old_run'],ledger.plan['new_run'],'RECOVER_AND_START_DISTINCT_CONTEXT',x['approved_by']) and row[6] is False)
 require(ledger.id not in (x['authority_id'],y['authority_id'],ledger.plan['close_id']))
 cur.execute('SELECT clock_timestamp()');now=cur.fetchone()[0]
 require(now<row[5] and all(now<s.f.instant(child['valid_until'])<=row[5] for child in (x,y)))
 return x,y,row[5],now

def acknowledged(cur,ledger,step):
 from pipeline_ledger import digest
 expected={
 'close':dict(status='CLOSED_QUARANTINED_NOT_OPERATIONAL',stage='closed_quarantined',operational=False,retry_allowed=False),
 'successor':dict(status='SUCCESSOR_STAGED_BLOCKED',ready=False,create_enabled=False,provider_write=False,retry_allowed=False)}
 require(step in expected)
 cur.execute("SELECT 'ACK',ordinal,payload_sha256 FROM nexus_admin_recovery_v1.audit WHERE authority_id=%s AND purpose='RECOVER_AND_START_DISTINCT_CONTEXT' AND phase=%s UNION ALL SELECT 'INTENT',ordinal,request_sha256 FROM nexus_admin_recovery_v1.attempts WHERE authority_id=%s AND purpose='RECOVER_AND_START_DISTINCT_CONTEXT' AND phase=%s ORDER BY 1",(ledger.id,step,ledger.id,step))
 rows=cur.fetchall();index=ledger.plan['order'].index(step)
 require(rows==[('ACK',index,digest(expected[step])),('INTENT',index,ledger.plan['step_digests'][step])])

def admitted_materialization(cur,ledger,step):
 require(step in ('materialize_successor','materialize_activation'))
 cur.execute("SELECT 'ACK',ordinal,payload_sha256 FROM nexus_admin_recovery_v1.audit WHERE authority_id=%s AND purpose='RECOVER_AND_START_DISTINCT_CONTEXT' AND phase=%s UNION ALL SELECT 'INTENT',ordinal,request_sha256 FROM nexus_admin_recovery_v1.attempts WHERE authority_id=%s AND purpose='RECOVER_AND_START_DISTINCT_CONTEXT' AND phase=%s ORDER BY 1",(ledger.id,step,ledger.id,step))
 require(cur.fetchall()==[('INTENT',ledger.plan['order'].index(step),ledger.plan['step_digests'][step])])


def _connect(ledger):
 candidate=ledger.connect();require_transactional(candidate,idle=True);return candidate

def materialize_successor(*,ledger,env,old_wiring,bridge,execute=False):
 require(execute is True)
 from authenticated_bridge import AuthenticatedBridge,PrivateArchive
 from concrete_wiring import PrivateRuntimeWiring
 require(type(bridge) is AuthenticatedBridge and type(bridge.archive) is PrivateArchive and type(old_wiring) is PrivateRuntimeWiring)
 con=_connect(ledger);committing=False
 try:
  with con.cursor() as cur:
   cur.execute("SET LOCAL lock_timeout='2s';SET LOCAL statement_timeout='10s'")
   c.owner_identity(cur);approved=parent(cur,ledger);x,y,deadline,now=approved
   acknowledged(cur,ledger,'close');admitted_materialization(cur,ledger,'materialize_successor')
   packet=copy.deepcopy(x['packet_template']);old=packet['old_fence']
   require(old_wiring.run_id==packet['old_run'] and old_wiring.read_hash.hex()==old['group_id'] and old_wiring.custodian_nonce==old['custodian_nonce'])
   _,fields,_,_,_,store,ids,group=s.f.dependencies(env)
   require(group==old_wiring.read_hash and fields['clinic_id']==old['clinic_id'])
   fence,approvals,history=s.read_old_metadata(cur,group,fields['clinic_id'])
   require(fence==old and s.f.sha(approvals)==packet['old_approvals_sha256'] and s.f.sha(history)==packet['old_history_sha256'])
   require(s.f.sha(s.read_policies(cur))==packet['old_policies_sha256'])
   rows=s.f.capture(cur,ids,locking=True);require({k:s.f.sha(v) for k,v in rows.items()}==packet['finite']['preimages'])
   scope=store._open('operator-pilot-scope-v1',ids['scope'],rows['scope'][4:]);require({'source_ref':scope['source_ref'],'revision':scope['config_revision'],'digest':scope['config_digest']}==packet['scope_config_preimage'])
   closure=packet['closure']
   for table,field in (('audit','audit_sha256'),('attempts','attempt_sha256')):
    cur.execute("SELECT to_jsonb(a) FROM nexus_admin_recovery_v1."+table+" a WHERE authority_id=%s AND purpose='CLOSE_UNKNOWN_ONLY' AND phase='close' FOR SHARE",(closure['reconciliation_id'],));row=cur.fetchone();require(row is not None and cur.fetchone() is None);closure[field]=s.f.sha(row[0])
   packet['external_evidence']='0'*64
   s.validate_successor(packet,now,create_disabled_target=c.create_disabled_target(packet));s.verify_closure(cur,packet,approvals)
   archive=dict(kind='CLOSED_SUCCESSOR_PREIMAGE',group=old['group_id'],run=old['run_id'],bundle_sha256=s.f.sha(s.archive_bundle(packet)))
   packet['external_evidence']=bridge.archive.write_successor_preimage(archive)
   require(bridge.read_verified_archive(packet['external_evidence'])==dict(archive,sha256=packet['external_evidence']))
   payload=dict(action='SUCCEED_CLOSED_ONLY',packet=packet,component_sha256=x['component_sha256'],render_owner=x['render_owner'],worker_service=x['worker_service'],web_service=x['web_service'])
   require(parent(cur,ledger)[:3]==approved[:3])
   cur.execute("INSERT INTO nexus_admin_recovery_v1.authorities(authority_id,purpose,payload,approved_by,valid_until,revoked) VALUES(%s,'SUCCEED_CLOSED_ONLY',%s::jsonb,%s,%s,FALSE) RETURNING authority_id",(x['authority_id'],s.f.encode(payload).decode(),x['approved_by'],s.f.instant(x['valid_until'])));require(cur.fetchone()==(x['authority_id'],) and cur.fetchone() is None)
   require(parent(cur,ledger)[:3]==approved[:3])
  committing=True;con.commit()
  with con.cursor() as cur:
   cur.execute("SELECT payload,approved_by,valid_until,revoked FROM nexus_admin_recovery_v1.authorities WHERE purpose='SUCCEED_CLOSED_ONLY' AND authority_id=%s",(x['authority_id'],));require(cur.fetchone()==(payload,x['approved_by'],s.f.instant(x['valid_until']),False))
  con.rollback()
  return dict(status='CHILD_AUTHORITY_CREATED',authority_id=x['authority_id'],purpose='SUCCEED_CLOSED_ONLY',payload_sha256=s.f.sha(payload))
 except BaseException:
  if not committing:con.rollback()
  raise
 finally:con.close()

def materialize_activation(*,ledger,new_wiring,bridge,execute=False):
 require(execute is True)
 require(ledger.plan['child_authority_templates']['allow_activation_authority'] is True)
 require(not c.create_disabled_target(ledger.plan['child_authority_templates']['successor']['packet_template']))
 from authenticated_bridge import AuthenticatedBridge
 from concrete_wiring import PrivateRuntimeWiring
 require(type(bridge) is AuthenticatedBridge and type(new_wiring) is PrivateRuntimeWiring)
 con=_connect(ledger);committing=False
 try:
  with con.cursor() as cur:
   cur.execute("SET LOCAL lock_timeout='2s';SET LOCAL statement_timeout='10s'")
   a.identity(cur);approved=parent(cur,ledger);x,y,deadline,now=approved
   acknowledged(cur,ledger,'close');acknowledged(cur,ledger,'successor');admitted_materialization(cur,ledger,'materialize_activation')
   template=x['packet_template'];require(new_wiring.run_id==template['new_run'] and new_wiring.read_hash.hex()==template['old_fence']['group_id'] and new_wiring.custodian_nonce==template['finite']['custodian_nonce'] and new_wiring.approved_by==y['approved_by'])
   cur.execute("SELECT to_jsonb(a) FROM nexus_admin_recovery_v1.audit a WHERE purpose='SUCCEED_CLOSED_ONLY' AND phase='successor' AND authority_id=%s FOR SHARE",(x['authority_id'],));row=cur.fetchone();require(row is not None and cur.fetchone() is None);successor_audit=row[0]
   cur.execute("SELECT payload,approved_by,valid_until,revoked FROM nexus_admin_recovery_v1.authorities WHERE purpose='SUCCEED_CLOSED_ONLY' AND authority_id=%s FOR SHARE",(x['authority_id'],));row=cur.fetchone();require(row is not None and row[1:]==(x['approved_by'],s.f.instant(x['valid_until']),False));child=row[0]
   packet=child['packet'];normalized=copy.deepcopy(packet);normalized.pop('external_evidence');normalized['closure'].pop('audit_sha256');normalized['closure'].pop('attempt_sha256');require(normalized==template)
   require({k:child[k] for k in ('action','component_sha256','render_owner','worker_service','web_service')}==dict(action='SUCCEED_CLOSED_ONLY',component_sha256=x['component_sha256'],render_owner=x['render_owner'],worker_service=x['worker_service'],web_service=x['web_service']))
   require(successor_audit['packet_sha256']==s.f.sha(packet) and successor_audit['closure_id']==packet['closure']['reconciliation_id'] and successor_audit['before_fence']==packet['old_fence'] and successor_audit['after_fence']==s.planned_fence(packet))
   expected=successor_audit['result'];require(expected['result']['old_claims_preserved'] is True and expected['result']['closure_audit_preserved'] is True and expected['result']['create_enabled'] is False and expected['result']['ready'] is False)
   # wiring.env intentionally may contain only OAuth-client configuration. Use
   # exact already-bound object dependencies instead of discovering credentials.
   fields=new_wiring.reader.fields;store=new_wiring.kwargs['store'];deps=new_wiring.kwargs['deps'];payload=new_wiring.kwargs['payload']
   from nexus_adaptacao.google_oauth_pg_storage import _digest
   sf=dict(fields,service_id='consulta-piloto');ids={'read':_digest(deps.index_key,'calendar-read-policy-binding',[payload[k] for k in ('operator_id','clinic_id','calendar_id','google_account')]),'write':new_wiring.policy_hash,'scope':store._index('operator-pilot-scope-v1',[sf[k] for k in ('operator_id','clinic_id','calendar_id','google_account','service_id','professional_id','unit_id')]),'window':fields['clinic_id']}
   fence,approvals,history=s.read_old_metadata(cur,new_wiring.read_hash,fields['clinic_id']);rows=s.f.capture(cur,ids,locking=True)
   actual=dict(fence=fence,approvals_sha256=s.f.sha(approvals),history_sha256=s.f.sha(history),policies_sha256=s.f.sha(s.read_policies(cur)),protected_rows_sha256=s.f.sha(rows))
   require(actual==expected['postimage']);s.verify_closure(cur,packet,approvals)
   policy=rows['write'];require(policy[4] is False and policy[6:8]==(False,False))
   g=dict(action='ACTIVATE_SUCCESSOR_AND_START',component_sha256=y['component_sha256'],successor_id=x['authority_id'],successor_audit_sha256=s.f.sha(successor_audit),group=fence['group_id'],run=fence['run_id'],generation=fence['generation'],custodian=fence['custodian_nonce'],policy_preimage_sha256=s.f.sha(policy),operations=y['operations'],render_owner=x['render_owner'],worker_service=x['worker_service'],web_service=x['web_service'])
   require(parent(cur,ledger)[:3]==approved[:3])
   cur.execute("INSERT INTO nexus_admin_recovery_v1.authorities(authority_id,purpose,payload,approved_by,valid_until,revoked) VALUES(%s,'ACTIVATE_SUCCESSOR_AND_START',%s::jsonb,%s,%s,FALSE) RETURNING authority_id",(y['authority_id'],s.f.encode(g).decode(),y['approved_by'],s.f.instant(y['valid_until'])));require(cur.fetchone()==(y['authority_id'],) and cur.fetchone() is None)
   require(parent(cur,ledger)[:3]==approved[:3])
  committing=True;con.commit()
  with con.cursor() as cur:
   cur.execute("SELECT payload,approved_by,valid_until,revoked FROM nexus_admin_recovery_v1.authorities WHERE purpose='ACTIVATE_SUCCESSOR_AND_START' AND authority_id=%s",(y['authority_id'],));require(cur.fetchone()==(g,y['approved_by'],s.f.instant(y['valid_until']),False))
  con.rollback()
  return dict(status='CHILD_AUTHORITY_CREATED',authority_id=y['authority_id'],purpose='ACTIVATE_SUCCESSOR_AND_START',payload_sha256=s.f.sha(g))
 except BaseException:
  if not committing:con.rollback()
  raise
 finally:con.close()
