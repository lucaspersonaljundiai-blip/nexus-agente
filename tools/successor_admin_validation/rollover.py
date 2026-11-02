"""LOCAL PROPOSAL ONLY: exact administrative successor, never reset or retry.
No CLI, default action, provider, credential plaintext, schema or privilege grant operation.
The caller must have a NEW explicit operational authorization, not old approval.
"""
import hashlib,json,os,re,stat
from datetime import datetime,timezone
from pathlib import Path
import finite_authorities as f
import recover as recovery
require=f.require
OWNER=f.OWNER
TABLES=f.TABLES
CODE=f.CODE
DIGEST=f.DIGEST
ACK='apply-distinct-run-after-expiry-once-preserve-all-claims'
POLICIES={
 ('nexus_pilot_refresh_v1.fences','pilot_runtime_fence_read'),
 ('nexus_pilot_refresh_v1.fences','pilot_runtime_fence_lock'),
 ('nexus_pilot_refresh_v1.operations','pilot_runtime_lease_select'),
 ('nexus_pilot_refresh_v1.operations','pilot_runtime_lease_delete'),
 ('nexus_pilot_refresh_v1.operations','pilot_runtime_lease_insert'),
 ('public.nexus_family_pilot_window_history','pilot_runtime_history_read'),
 ('public.nexus_family_cancel_confirmations','pilot_runtime_cancel_run')}
FENCE_COLS=('lock_anchor','group_id','clinic_id','run_id','generation','state','owner_nonce','maintenance_until','authority_until','read_refresh_authorized','write_refresh_authorized','refresh_ready_until','custodian_nonce')

def validate_successor(packet,now):
 require(type(packet) is dict and set(packet)=={'finite','old_run','new_run','old_fence','old_approvals_sha256','old_history_sha256','old_policies_sha256','scope_config_preimage','external_evidence'})
 p=packet['finite'];t=f.validate_packet(p,now)
 for key in ('old_run','new_run'):require(type(packet[key]) is str and re.fullmatch('prep-[0-9a-f]{32}',packet[key]) is not None)
 require(packet['new_run']!=packet['old_run'])
 old=packet['old_fence'];require(type(old) is dict and set(old)==set(FENCE_COLS))
 require(old['run_id']==packet['old_run'] and old['clinic_id']=='nexus-piloto' and old['lock_anchor'] is True)
 require(type(old['generation']) is int and 1<=old['generation']<9223372036854775807)
 require(old['state']=='RUNNING' and old['owner_nonce'] is None and old['maintenance_until'] is None and old['refresh_ready_until'] is None)
 require(old['read_refresh_authorized'] is True and old['write_refresh_authorized'] is True)
 require(type(old['group_id']) is str and re.fullmatch('[0-9a-f]{64}',old['group_id']))
 require(type(old['custodian_nonce']) is str and re.fullmatch('[0-9a-f]{64}',old['custodian_nonce']))
 require(old['custodian_nonce']!=p['custodian_nonce'] and f.instant(old['authority_until'])<now)
 for key in ('old_approvals_sha256','old_history_sha256','old_policies_sha256'):require(type(packet[key]) is str and re.fullmatch('[0-9a-f]{64}',packet[key]))
 scope=packet['scope_config_preimage'];require(type(scope) is dict and set(scope)=={'source_ref','revision','digest'})
 require(type(scope['revision']) is int and scope['revision']>=1 and type(scope['digest']) is str and re.fullmatch('[0-9a-f]{64}',scope['digest']))
 target=p['config'];require(scope['source_ref']==target['source_ref'])
 require((scope['revision']==target['revision'] and scope['digest']==target['digest']) or scope['revision']==target['previous_revision'])
 return t

def planned_fence(packet):
 old=packet['old_fence'];p=packet['finite'];new=dict(old)
 new.update(run_id=packet['new_run'],generation=old['generation']+1,authority_until=f.instant(p['T1']).isoformat(),custodian_nonce=p['custodian_nonce'])
 return new

def canonical(value):return json.loads(f.encode(value))

def archive_bundle(packet):
 return {'finite_packet_sha256':f.sha(packet['finite']),'scope_config_preimage':packet['scope_config_preimage'],'kind':'fence-operational-state-before-and-planned-after','before':packet['old_fence'],'after':planned_fence(packet),'old_approvals_sha256':packet['old_approvals_sha256'],'old_history_sha256':packet['old_history_sha256'],'old_policies_sha256':packet['old_policies_sha256']}

def verify_external_evidence(packet,receipt):
 """Readback receipt is external operator evidence, NOT self-proving storage.
 Same-host files alone do not satisfy this; execution must verify truthful receipt.
 No archive upload/network capability is included in this module.
 """
 require(type(receipt) is dict and set(receipt)=={'archive_sha256','readback_sha256','persisted_outside_worker','reference','verified_by','verified_at','approved_snapshot_retention','sole_executor','other_writers_excluded'})
 digest=f.sha(archive_bundle(packet))
 require(receipt['archive_sha256']==receipt['readback_sha256']==digest)
 require(all(receipt[k] is True for k in ('persisted_outside_worker','approved_snapshot_retention','sole_executor','other_writers_excluded')))
 require(all(type(receipt[k]) is str and 1<=len(receipt[k])<=256 and all(ord(c)>=32 for c in receipt[k]) for k in ('reference','verified_by')))
 verified=f.instant(receipt['verified_at']);require(verified<=datetime.now(timezone.utc))
 require(f.sha(receipt)==packet['external_evidence'])

def read_policies(cur):
 expected=recovery.pins();targets=sorted({x['relation'] for x in expected})
 cur.execute(recovery.POLICY_SQL,(recovery.ROLE,targets));return cur.fetchall()

def successor_policies(rows,old_run,new_run):
 """Only exact quoted literal changes in seven pinned rows. No broadening/OR."""
 require(re.fullmatch('prep-[0-9a-f]{32}',old_run) and re.fullmatch('prep-[0-9a-f]{32}',new_run) and old_run!=new_run)
 output=[];seen=set();old="'"+old_run+"'::text";new="'"+new_run+"'::text"
 for row in rows:
  require(len(row)==10 and tuple(row[7:])==(True,True,True))
  values=list(row);key=tuple(row[:2]);require(key not in seen);seen.add(key)
  if key in POLICIES:
   require(any(old in (row[n] or '') for n in (5,6)))
   for n in (5,6):
    if values[n] is not None:values[n]=values[n].replace(old,new)
  else:require(all(old not in (row[n] or '') for n in (5,6)))
  output.append(tuple(values))
 require(POLICIES<=seen)
 return output

def policy_postimage_manifest(before,old_run,new_run):
 """Pure proposal metadata; never writes pins or grants operational approval."""
 after=successor_policies(before,old_run,new_run)
 expected={(row['relation'],row['polname']):dict(row) for row in recovery.pins()}
 require(set(expected)=={tuple(row[:2]) for row in before})
 for row in after:
  expected[tuple(row[:2])]['expression_md5']=hashlib.md5(((row[5] or '')+'|'+(row[6] or '')).encode()).hexdigest()
 return {'policies':[expected[key] for key in sorted(expected)],'proposed_only':True,'authorization_granted':False,'expected_rows_sha256':f.sha(after)}


def retarget_policies(cur,before,after):
 for old,new in zip(before,after):
  if old==new:continue
  require(tuple(old[:2]) in POLICIES and old[:5]==new[:5] and old[7:]==new[7:])
  sql='ALTER POLICY '+old[1]+' ON '+old[0]
  if old[5] is not None:sql+=' USING ('+new[5]+')'
  if old[6] is not None:sql+=' WITH CHECK ('+new[6]+')'
  cur.execute(sql)
 require(read_policies(cur)==after)

def read_old_metadata(cur,group,clinic,*,locking=True):
 cur.execute('SELECT '+','.join(FENCE_COLS)+' FROM nexus_pilot_refresh_v1.fences WHERE group_id=%s'+(' FOR UPDATE' if locking else ''),(group,));row=cur.fetchone();require(row is not None)
 fence=canonical(dict(zip(FENCE_COLS,row)))
 cur.execute('SELECT to_jsonb(a) FROM nexus_pilot_refresh_v1.private_approvals a WHERE group_id=%s ORDER BY run_id,custodian_nonce'+(' FOR UPDATE' if locking else ''),(group,));approvals=[x[0] for x in cur.fetchall()]
 cur.execute('SELECT to_jsonb(h) FROM public.nexus_family_pilot_window_history h WHERE clinic_id=%s ORDER BY run_id',(clinic,));history=[x[0] for x in cur.fetchall()]
 return fence,approvals,history

def assert_old_approval(packet,approvals,now):
 old=packet['old_fence'];p=packet['finite'];found=[]
 for row in approvals:
  require(row['run_id']!=packet['new_run'])
  require(row['custodian_nonce']!=p['custodian_nonce'] and row['reference']!=p['approval_ref'])
  require(f.instant(row['approved_until'])<now and f.instant(row['authority_valid_until'])<now)
  if row['run_id']==packet['old_run'] and row['custodian_nonce']==old['custodian_nonce']:found.append(row)
 require(len(found)==1)
 row=found[0];require(row['execution_claim_nonce'] is not None and row['execution_claimed_at'] is not None)
 require(row['run_closes_at']==row['approved_until'])


def replace_fence(cur,packet,group):
 old=packet['old_fence'];new=planned_fence(packet)
 cur.execute("UPDATE nexus_pilot_refresh_v1.fences SET run_id=%s,generation=generation+1,authority_until=%s,custodian_nonce=%s WHERE group_id=%s AND run_id=%s AND generation=%s AND state='RUNNING' AND owner_nonce IS NULL AND maintenance_until IS NULL AND refresh_ready_until IS NULL AND authority_until=%s AND custodian_nonce=%s AND read_refresh_authorized AND write_refresh_authorized AND lock_anchor RETURNING "+','.join(FENCE_COLS),(new['run_id'],f.instant(new['authority_until']),new['custodian_nonce'],group,old['run_id'],old['generation'],f.instant(old['authority_until']),old['custodian_nonce']))
 row=cur.fetchone();require(row is not None and canonical(dict(zip(FENCE_COLS,row)))==new and cur.fetchone() is None)
 return new

def stage(cur,env,packet,receipt):
    p=packet['finite']
    verify_external_evidence(packet,receipt)
    """Concrete SQL staging, caller transaction and sole-owner external exclusion."""
    import common
    from recover import verify_applied_policies
    from nexus_adaptacao.google_approved_service_config_pg import _decode_approved_row
    from nexus_adaptacao.family_pilot_window import replace_closed_window
    from fenced_maintenance import FencedLiveChecks
    f.identity(cur,False)
    dsn,fields,sf,deps,vault,store,ids,group=f.dependencies(env)
    # Only seven reviewed ALTER POLICY statements; no structural DDL or grants.
    cur.execute("SET LOCAL lock_timeout='2s'");cur.execute("SET LOCAL statement_timeout='10s'")
    cur.execute('LOCK TABLE '+','.join(TABLES.values())+',nexus_pilot_refresh_v1.fences,nexus_pilot_refresh_v1.operations,nexus_pilot_refresh_v1.private_approvals,public.nexus_family_pilot_window_history,public.nexus_family_cancel_confirmations IN EXCLUSIVE MODE NOWAIT')
    clinics,runs,groups=verify_applied_policies(cur);require(clinics==[fields['clinic_id']] and groups==[group.hex()] and runs==[packet['old_run']]);run=packet['new_run']
    before_policies=read_policies(cur);require(f.sha(before_policies)==packet['old_policies_sha256'])
    after_policies=successor_policies(before_policies,packet['old_run'],run)
    common.custody(cur,OWNER,changes_enabled=True)
    common.fixed.custody(cur)
    for table in (TABLES['scope'],'nexus_operator_pilot_scope_v1.revision_seq'):
        cur.execute('SELECT relowner=(SELECT oid FROM pg_roles WHERE rolname=current_user) FROM pg_class WHERE oid=%s::regclass',(table,));require(cur.fetchone()==(True,))
    cur.execute("SELECT has_table_privilege('nexus_pilot_runtime_v1','nexus_operator_pilot_scope_v1.scopes','INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER'),has_any_column_privilege('nexus_pilot_runtime_v1','nexus_operator_pilot_scope_v1.scopes','INSERT,UPDATE,REFERENCES'),has_sequence_privilege('nexus_pilot_runtime_v1','nexus_operator_pilot_scope_v1.revision_seq','USAGE,SELECT,UPDATE')");require(cur.fetchone()==(False,False,False))
    cur.execute("SELECT c.relowner=(SELECT oid FROM pg_roles WHERE rolname=current_user),has_table_privilege('nexus_pilot_runtime_v1',c.oid,'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER'),has_any_column_privilege('nexus_pilot_runtime_v1',c.oid,'SELECT,INSERT,UPDATE,REFERENCES') FROM pg_class c WHERE c.oid='nexus_pilot_refresh_v1.private_approvals'::regclass")
    require(cur.fetchone()==(True,False,False))
    common.principal(cur,store,fields,True)
    # Actual journal guard; never a caller-provided successful callback.
    def deny_unused(*args):raise PermissionError('No provider/authority callback in staging')
    FencedLiveChecks(connect=deny_unused,clinic_id=fields['clinic_id'],private_user=OWNER,binding_check=deny_unused,changes_enabled=True,professional_id=fields['professional_id']).inspect_journals(cur)
    cur.execute('SELECT clock_timestamp()');now=cur.fetchone()[0];t=validate_successor(packet,now)
    old_fence,old_approvals,old_history=read_old_metadata(cur,group,fields['clinic_id'])
    require(old_fence==packet['old_fence'] and f.sha(old_approvals)==packet['old_approvals_sha256'] and f.sha(old_history)==packet['old_history_sha256'])
    assert_old_approval(packet,old_approvals,now)
    require(all(h['run_id']!=run for h in old_history))
    old=f.capture(cur,ids,locking=True);require({k:f.sha(v) for k,v in old.items()}==p['preimages'])
    r,w,s,window=(old[k] for k in ('read','write','scope','window'))
    require(r[2:6]==(True,True,False,False) and w[2:4]==(True,True) and w[8:10]==(False,False) and s[2:4]==(True,False))
    require(window[1]<now and window[3]==packet['old_run'] and window[1]<f.instant(old_fence['authority_until'])<now)
    # Policy/principal/scope envelopes only; credential plaintext NEVER selected.
    cur.execute('SELECT credential_ref FROM nexus_google_write_oauth_v1.credentials WHERE binding_hash=%s FOR SHARE',(vault._binding_fields(common.binding_fields(fields)),));wr=cur.fetchone();require(wr is not None)
    from nexus_adaptacao.google_oauth_pg_storage import _unique_object
    read_plain=json.loads(deps.cipher.open('calendar-read-policy',ids['read'],r[6:]),object_pairs_hook=_unique_object)
    require(read_plain==common.fixed.payload_from_env(env))
    cur.execute('SELECT binding_hash FROM nexus_oauth_v1.tokens WHERE binding_hash=%s FOR SHARE',(group,));require(cur.fetchone()==(group,))
    decoded=common.policy(cur,deps,fields,bytes(wr[0]),True)
    require(decoded.revision==w[0])
    scope=store._open('operator-pilot-scope-v1',ids['scope'],s[4:])
    require(set(scope)==set(sf)|{'source_ref','config_revision','config_digest','max_age_seconds'} and all(scope[k]==v for k,v in sf.items()) and scope['max_age_seconds']==60)
    require({'source_ref':scope['source_ref'],'revision':scope['config_revision'],'digest':scope['config_digest']}==packet['scope_config_preimage'])
    cb={k:sf[k] for k in ('clinic_id','calendar_id','service_id','professional_id','unit_id')};ch=store._index('approved-service-config-v1',list(cb.values()))
    cur.execute('SELECT h.source_ref,h.revoked_at,h.revocation_ref,r.revision,r.config_digest,r.valid_from,r.valid_until,r.approved_at,r.supersedes_revision,r.key_id,r.nonce,r.ciphertext FROM nexus_approved_service_config_v1.heads h JOIN nexus_approved_service_config_v1.revisions r ON (r.binding_hash,r.revision)=(h.binding_hash,h.revision) WHERE h.binding_hash=%s FOR SHARE OF h,r',(ch,))
    cr=cur.fetchone();c=p['config'];approved=_decode_approved_row(store,cr,cb,now,revision=c['revision'],digest=c['digest'])
    require(approved.source_ref==c['source_ref'] and approved.approver_subject==fields['google_account'] and approved.approver_ref==fields['operator_id'] and approved.supersedes_revision==c['previous_revision'] and cr[5]<=t['P'] and cr[6]>=t['A'])
    cur.execute('SELECT NOT EXISTS(SELECT 1 FROM nexus_pilot_refresh_v1.operations WHERE group_id=%s)',(group,));require(cur.fetchone()==(True,))
    for table,binding in (('nexus_google_write_oauth_v1.credential_locks',vault._binding_fields(common.binding_fields(fields))),('nexus_oauth_v1.enrollment_locks',group)):
        cur.execute('SELECT NOT EXISTS(SELECT 1 FROM '+table+' WHERE binding_hash=%s)',(binding,));require(cur.fetchone()==(True,))
    roles=['PAI','ESPOSA','MAE','IRMA']
    cur.execute('SELECT count(*)=4,count(DISTINCT role)=4,COALESCE(bool_and(consent_confirmed),false) FROM public.nexus_family_pilot_contacts WHERE clinic_id=%s AND role=ANY(%s)',(fields['clinic_id'],roles));require(cur.fetchone()==(True,True,True))
    cur.execute('SELECT NOT EXISTS(SELECT 1 FROM public.nexus_family_pilot_bookings WHERE clinic_id=%s)',(fields['clinic_id'],));require(cur.fetchone()==(True,))
    revisions={}
    for name,assign,args in (('read','valid_until=%s',(t['A'],)),('write','valid_until=%s,create_authorized=TRUE,cancel_authorized=TRUE,reschedule_authorized=TRUE,refresh_authorized=TRUE',(t['A'],))):
        cur.execute('UPDATE '+TABLES[name]+' SET '+assign+' WHERE binding_hash=%s AND revision=%s RETURNING revision',(*args,ids[name],old[name][0]));new=cur.fetchone();require(new is not None and new[0]>old[name][0]);revisions[name]=new[0]
    scope.update({'source_ref':c['source_ref'],'config_revision':c['revision'],'config_digest':c['digest']})
    envelope=store._seal('operator-pilot-scope-v1',ids['scope'],scope)
    cur.execute('UPDATE '+TABLES['scope']+" SET revision=nextval('nexus_operator_pilot_scope_v1.revision_seq'),valid_until=%s,key_id=%s,nonce=%s,ciphertext=%s WHERE binding_hash=%s AND revision=%s RETURNING revision",(t['A'],*envelope,ids['scope'],s[0]));sr=cur.fetchone();require(sr is not None and sr[0]>s[0])
    replace_closed_window(cur,fields['clinic_id'],run_id=run,expected_opens_at=window[0],expected_closes_at=window[1],expected_run_id=window[3],starts_at=t['T0'],actor_id=p['approved_by'],approval_id=p['approval_ref'],reason='Explicit finite pilot authorization; preserve historical evidence',approval_expires_at=t['approval_expires_at'])
    replace_fence(cur,packet,group)
    columns='group_id,run_id,custodian_nonce,reference,policy_binding_hash,read_binding_hash,write_binding_hash,valid_from,approved_until,run_opens_at,run_closes_at,read_authorized,write_authorized,revoked,source_ref,config_revision,config_digest,approved_by,code_hash,deployment_ref,minimum_policy_revision,scope_revision,policy_ref,consent_ref,authority_valid_until'
    values=(group,run,p['custodian_nonce'],p['approval_ref'],ids['write'],group,vault._binding_fields(common.binding_fields(fields)),t['P'],t['T1'],t['T0'],t['T1'],True,True,False,c['source_ref'],c['revision'],c['digest'],p['approved_by'],DIGEST,p['deployment_ref'],revisions['write'],sr[0],decoded.policy_ref,decoded.consent_ref,t['A'])
    cur.execute('INSERT INTO nexus_pilot_refresh_v1.private_approvals('+columns+') VALUES('+','.join(['%s']*len(values))+')',values)
    cur.execute('SELECT generation,state,owner_nonce,maintenance_until,authority_until,read_refresh_authorized,write_refresh_authorized,refresh_ready_until,custodian_nonce FROM nexus_pilot_refresh_v1.fences WHERE group_id=%s AND clinic_id=%s AND run_id=%s',(group,fields['clinic_id'],run))
    require(cur.fetchone()==(old_fence['generation']+1,'RUNNING',None,None,t['T1'],True,True,None,p['custodian_nonce']))
    cur.execute('SELECT '+columns+',execution_claim_nonce,execution_claimed_at FROM nexus_pilot_refresh_v1.private_approvals WHERE group_id=%s AND run_id=%s AND custodian_nonce=%s',(group,run,p['custodian_nonce']))
    require(cur.fetchone()==values+(None,None))
    after=f.capture(cur,ids)
    require(after['read'][0]==revisions['read'] and after['read'][1]==t['A'] and after['read'][2:]==r[2:])
    require(after['write'][0]==revisions['write'] and after['write'][1]==t['A'] and after['write'][2:4]==w[2:4] and after['write'][4:8]==(True,True,True,True) and after['write'][8:]==w[8:])
    require(after['scope'][0]==sr[0] and after['scope'][1]==t['A'] and after['scope'][2:4]==s[2:4] and store._open('operator-pilot-scope-v1',ids['scope'],after['scope'][4:])==scope)
    require(after['window'][:4]==(t['T0'],t['T1'],7200,run) and after['window'][4]==window[4])
    cur.execute('SELECT clock_timestamp()');validate_successor(packet,cur.fetchone()[0])
    # Preserve all existing approvals/claims and history byte-for-byte.
    final_fence,final_approvals,final_history=read_old_metadata(cur,group,fields['clinic_id'])
    require(final_fence==planned_fence(packet))
    require([a for a in final_approvals if a['run_id']!=run]==old_approvals and len(final_approvals)==len(old_approvals)+1)
    require([h for h in final_history if h['run_id']!=run]==old_history and len(final_history)==len(old_history)+1)
    retarget_policies(cur,before_policies,after_policies)
    cur.execute('SELECT clock_timestamp()');validate_successor(packet,cur.fetchone()[0])
    return {'fence_before_sha256':f.sha(old_fence),'fence_after_sha256':f.sha(final_fence),'policies_after_sha256':f.sha(after_policies),'old_claims_preserved':True,'provider_called':False,'ready':False}

def guard(env):
 require(env.get('RENDER_SERVICE_ID')=='srv-dbj8rk942hec73cb5beg' and env.get('RENDER_GIT_COMMIT')==CODE)
 recovery.source_check()

def capture_readonly(env,*,ack=None):
 require(ack=='capture-successor-preimages-only-no-approval')
 guard(env)
 import common
 dsn,fields,sf,deps,vault,store,ids,group=f.dependencies(env)
 conn=common.connect_private(dsn,readonly=True)
 try:
  with conn.cursor() as cur:
   f.identity(cur,True);clinics,runs,groups=recovery.verify_applied_policies(cur)
   require(clinics==[fields['clinic_id']] and groups==[group.hex()])
   fence,approvals,history=read_old_metadata(cur,group,fields['clinic_id'],locking=False)
   policies=read_policies(cur);preimages=f.capture(cur,ids)
   scope=store._open('operator-pilot-scope-v1',ids['scope'],preimages['scope'][4:])
   scope_config={'source_ref':scope['source_ref'],'revision':scope['config_revision'],'digest':scope['config_digest']}
   cur.execute('SELECT clock_timestamp()');now=cur.fetchone()[0]
   return {'policy_rows_private':policies,'scope_config_preimage':scope_config,'observed_at':now.isoformat(),'old_run':runs[0],'old_fence':fence,'old_approvals_sha256':f.sha(approvals),'old_history_sha256':f.sha(history),'old_policies_sha256':f.sha(policies),'finite_preimages':{k:f.sha(v) for k,v in preimages.items()},'authorization_granted':False}
 finally:conn.rollback();conn.close()

def apply_once(env,packet,receipt,attempt_path,*,ack=None):
 """Never retries a consumed marker/unknown transaction; never invents user authorization.
 Packet values are proposed authority; external user approval remains mandatory.
 """
 require(ack==ACK);guard(env);validate_successor(packet,datetime.now(timezone.utc));verify_external_evidence(packet,receipt)
 path=Path(attempt_path);parent=path.parent.lstat()
 require(stat.S_ISDIR(parent.st_mode) and stat.S_IMODE(parent.st_mode)==0o700 and parent.st_uid==os.geteuid())
 fd=os.open(path,os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW|os.O_WRONLY,0o600)
 with os.fdopen(fd,'wb') as stream:stream.write(f.encode({'status':'ATTEMPT_CONSUMED_NO_RETRY','packet_sha256':f.sha(packet),'archive_sha256':f.sha(archive_bundle(packet))}));stream.flush();os.fsync(stream.fileno())
 import common
 conn=None;committing=False;phase='private_connection'
 try:
  dsn,user,_=common.configuration(env);require(user==OWNER);conn=common.connect_private(dsn)
  with conn.cursor() as cur:
   phase='successor_stage';postimage=stage(cur,env,packet,receipt)
   phase='commit';committing=True;cur.execute('COMMIT');require(cur.statusmessage=='COMMIT')
  return dict(status='COMMIT_ACKNOWLEDGED_NOT_READY',**postimage)
 except BaseException:
  if conn is not None and not committing:conn.rollback()
  return {'status':'RECONCILIATION_REQUIRED_NO_RETRY' if committing else 'ABORTED_NO_RETRY','phase':phase,'provider_called':False,'ready':False}
 finally:
  if conn is not None:conn.close()
