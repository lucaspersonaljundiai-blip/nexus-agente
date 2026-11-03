"""LOCAL REVIEW ONLY. No provider, DDL, config approval or credential decryption.
A packet is an audit target, not proof of authorization; sole operator must obtain
specific approval and exclude all other writers before invoking apply_once.
"""
import hashlib,json,os,re
from datetime import datetime,timedelta,timezone
from pathlib import Path

ACK='apply-exact-finite-authorities-once-no-provider'
CODE='62b86a8ca43f1e6c5c3915527852718b5ce2ecc3'
DIGEST='f712fd84d5c47c5c2f1410e14aa8078bd9b2d31cf5cf702591d1ea2d095057c1'
CREATE_OFF_CODE='aad19a241fd01393a50976c7da2d83c6d8665f69'
CREATE_OFF_DIGEST='b0bae7bf1c7777c7dfbe04d8a1bfc77d1e40f60112a2eefd85d4865810d8dee9'
OWNER='nexus_whatsapp_test_inbox_user'
TABLES={'read':'nexus_calendar_policy_v1.policies','write':'nexus_google_write_policy_v1.policies','scope':'nexus_operator_pilot_scope_v1.scopes','window':'public.nexus_family_pilot_window'}
COLS={'read':'revision,valid_until,read_authorized,clinic_consented,paused,revoked,key_id,nonce,ciphertext',
'write':'revision,valid_until,write_enrollment_authorized,clinic_write_consented,create_authorized,refresh_authorized,cancel_authorized,reschedule_authorized,paused,revoked,key_id,nonce,ciphertext',
'scope':'revision,valid_until,enabled,revoked,key_id,nonce,ciphertext',
'window':'opens_at,closes_at,duration_seconds,active_run_id,created_at'}

def require(v):
    if not v:raise PermissionError('Finite activation precondition failed')
def encode(v):
    def conv(x):
        if isinstance(x,datetime):return x.isoformat()
        if isinstance(x,(bytes,bytearray,memoryview)):return bytes(x).hex()
        raise TypeError('Unsupported private preimage')
    return json.dumps(v,sort_keys=True,separators=(',',':'),default=conv).encode()
def sha(v):return hashlib.sha256(encode(v)).hexdigest()
def instant(v):
    t=datetime.fromisoformat(v);require(t.tzinfo is not None and t.utcoffset()==timedelta(0));return t

def validate_packet(p,now,*,create_disabled_target=False):
    require(type(create_disabled_target) is bool)
    require(type(p) is dict and set(p)=={'code_sha','implementation_sha256','approval_ref','approved_by','deployment_ref','custodian_nonce','T0','T1','P','A','config','preimages','operations','approval_expires_at'})
    expected=(CREATE_OFF_CODE,CREATE_OFF_DIGEST) if create_disabled_target else (CODE,DIGEST)
    require((p['code_sha'],p['implementation_sha256'])==expected)
    for key in ('approval_ref','approved_by','deployment_ref'):
        require(type(p[key]) is str and 1<=len(p[key])<=256 and all(ord(c)>=32 for c in p[key]))
    require(re.fullmatch('[0-9a-f]{64}',p['custodian_nonce']) is not None)
    expected_operations={'read':True,'create':not create_disabled_target,'cancel':not create_disabled_target,'reschedule':not create_disabled_target,'refresh_read':True,'refresh_write':True}
    require(p['operations']==expected_operations and all(type(v) is bool for v in p['operations'].values()))
    t={k:instant(p[k]) for k in ('T0','T1','P','A','approval_expires_at')}
    require(t['T1']==t['T0']+timedelta(seconds=7200) and t['A']==t['T1']+timedelta(seconds=90))
    require(t['T0']-timedelta(minutes=15)<=t['P']<=now<t['T0'] and now<t['approval_expires_at']<=t['T0'])
    require(set(p['preimages'])==set(TABLES) and all(re.fullmatch('[0-9a-f]{64}',v) for v in p['preimages'].values()))
    c=p['config'];require(set(c)=={'source_ref','revision','digest','previous_revision'} and type(c['revision']) is int and type(c['previous_revision']) is int and c['revision']>c['previous_revision']>=1 and re.fullmatch('[0-9a-f]{64}',c['digest']))
    return t

def dependencies(env):
    import common
    from nexus_adaptacao.google_oauth_pg_storage import _binding,_digest
    from nexus_adaptacao.google_oauth_backend_http import VerifiedAccountBinding
    dsn,user,f=common.configuration(env);require(user==OWNER)
    def deny():raise PermissionError('Unexpected dependency connection')
    deps,vault,store=common.dependencies(env,dsn,deny)
    sf=dict(f,service_id='consulta-piloto')
    ids={'read':_digest(deps.index_key,'calendar-read-policy-binding',[f[k] for k in common.KEYS]),'write':_digest(deps.index_key,'google-write-policy-binding-v1',[f[k] for k in common.POLICY_KEYS]),'scope':store._index('operator-pilot-scope-v1',[sf[k] for k in ('operator_id','clinic_id','calendar_id','google_account','service_id','professional_id','unit_id')]),'window':f['clinic_id']}
    group=_binding(VerifiedAccountBinding(f['clinic_id'],f['calendar_id'],f['google_account']),deps.index_key)
    return dsn,f,sf,deps,vault,store,ids,group

def capture(cur,ids,*,locking=False):
    result={}
    for name,table in TABLES.items():
        cur.execute('SELECT '+COLS[name]+' FROM '+table+' WHERE '+('clinic_id' if name=='window' else 'binding_hash')+'=%s'+(' FOR UPDATE' if locking else ''),(ids[name],))
        row=cur.fetchone();require(row is not None);result[name]=tuple(row)
    return result

def identity(cur,readonly):
    cur.execute("SELECT current_database()='nexus_whatsapp_test_inbox',current_user=%s,session_user=current_user,current_setting('transaction_read_only')=%s,COALESCE((SELECT ssl FROM pg_stat_ssl WHERE pid=pg_backend_pid()),false),current_setting('server_version_num')='160015'",(OWNER,'on' if readonly else 'off'))
    require(cur.fetchone()==(True,)*6)

def stage(cur,env,p):
    """Concrete SQL staging, caller transaction and sole-owner external exclusion."""
    import common
    from recover import verify_applied_policies
    from nexus_adaptacao.google_approved_service_config_pg import _decode_approved_row
    from nexus_adaptacao.family_pilot_window import replace_closed_window
    from fenced_maintenance import FencedLiveChecks
    identity(cur,False)
    dsn,f,sf,deps,vault,store,ids,group=dependencies(env)
    # No DDL; serialize mutation and deny hidden existing authority/leases.
    cur.execute('LOCK TABLE '+','.join(TABLES.values())+',nexus_pilot_refresh_v1.fences,nexus_pilot_refresh_v1.operations,nexus_pilot_refresh_v1.private_approvals IN EXCLUSIVE MODE NOWAIT')
    clinics,runs,groups=verify_applied_policies(cur);require(clinics==[f['clinic_id']] and groups==[group.hex()]);run=runs[0]
    common.custody(cur,OWNER,changes_enabled=True)
    common.fixed.custody(cur)
    for table in (TABLES['scope'],'nexus_operator_pilot_scope_v1.revision_seq'):
        cur.execute('SELECT relowner=(SELECT oid FROM pg_roles WHERE rolname=current_user) FROM pg_class WHERE oid=%s::regclass',(table,));require(cur.fetchone()==(True,))
    cur.execute("SELECT has_table_privilege('nexus_pilot_runtime_v1','nexus_operator_pilot_scope_v1.scopes','INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER'),has_any_column_privilege('nexus_pilot_runtime_v1','nexus_operator_pilot_scope_v1.scopes','INSERT,UPDATE,REFERENCES'),has_sequence_privilege('nexus_pilot_runtime_v1','nexus_operator_pilot_scope_v1.revision_seq','USAGE,SELECT,UPDATE')");require(cur.fetchone()==(False,False,False))
    cur.execute("SELECT c.relowner=(SELECT oid FROM pg_roles WHERE rolname=current_user),has_table_privilege('nexus_pilot_runtime_v1',c.oid,'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER'),has_any_column_privilege('nexus_pilot_runtime_v1',c.oid,'SELECT,INSERT,UPDATE,REFERENCES') FROM pg_class c WHERE c.oid='nexus_pilot_refresh_v1.private_approvals'::regclass")
    require(cur.fetchone()==(True,False,False))
    common.principal(cur,store,f,True)
    # Actual journal guard; never a caller-provided successful callback.
    def deny_unused(*args):raise PermissionError('No provider/authority callback in staging')
    FencedLiveChecks(connect=deny_unused,clinic_id=f['clinic_id'],private_user=OWNER,binding_check=deny_unused,changes_enabled=True,professional_id=f['professional_id']).inspect_journals(cur)
    cur.execute('SELECT clock_timestamp()');now=cur.fetchone()[0];t=validate_packet(p,now)
    old=capture(cur,ids,locking=True);require({k:sha(v) for k,v in old.items()}==p['preimages'])
    r,w,s,window=(old[k] for k in ('read','write','scope','window'))
    require(r[2:6]==(True,True,False,False) and w[2:4]==(True,True) and w[8:10]==(False,False) and s[2:4]==(True,False))
    require(window[1]<now and window[3] is None)
    # Policy/principal/scope envelopes only; credential plaintext NEVER selected.
    cur.execute('SELECT credential_ref FROM nexus_google_write_oauth_v1.credentials WHERE binding_hash=%s FOR SHARE',(vault._binding_fields(common.binding_fields(f)),));wr=cur.fetchone();require(wr is not None)
    from nexus_adaptacao.google_oauth_pg_storage import _unique_object
    read_plain=json.loads(deps.cipher.open('calendar-read-policy',ids['read'],r[6:]),object_pairs_hook=_unique_object)
    require(read_plain==common.fixed.payload_from_env(env))
    cur.execute('SELECT binding_hash FROM nexus_oauth_v1.tokens WHERE binding_hash=%s FOR SHARE',(group,));require(cur.fetchone()==(group,))
    decoded=common.policy(cur,deps,f,bytes(wr[0]),True)
    require(decoded.revision==w[0])
    scope=store._open('operator-pilot-scope-v1',ids['scope'],s[4:])
    require(set(scope)==set(sf)|{'source_ref','config_revision','config_digest','max_age_seconds'} and all(scope[k]==v for k,v in sf.items()) and scope['max_age_seconds']==60)
    require(scope['config_revision']==p['config']['previous_revision'] and scope['source_ref']==p['config']['source_ref'])
    cb={k:sf[k] for k in ('clinic_id','calendar_id','service_id','professional_id','unit_id')};ch=store._index('approved-service-config-v1',list(cb.values()))
    cur.execute('SELECT h.source_ref,h.revoked_at,h.revocation_ref,r.revision,r.config_digest,r.valid_from,r.valid_until,r.approved_at,r.supersedes_revision,r.key_id,r.nonce,r.ciphertext FROM nexus_approved_service_config_v1.heads h JOIN nexus_approved_service_config_v1.revisions r ON (r.binding_hash,r.revision)=(h.binding_hash,h.revision) WHERE h.binding_hash=%s FOR SHARE OF h,r',(ch,))
    cr=cur.fetchone();c=p['config'];approved=_decode_approved_row(store,cr,cb,now,revision=c['revision'],digest=c['digest'])
    require(approved.source_ref==c['source_ref'] and approved.approver_subject==f['google_account'] and approved.approver_ref==f['operator_id'] and approved.supersedes_revision==c['previous_revision'] and cr[5]<=t['P'] and cr[6]>=t['A'])
    for table in ('fences','operations','private_approvals'):
        cur.execute('SELECT NOT EXISTS(SELECT 1 FROM nexus_pilot_refresh_v1.'+table+' WHERE group_id=%s)',(group,));require(cur.fetchone()==(True,))
    for table,binding in (('nexus_google_write_oauth_v1.credential_locks',vault._binding_fields(common.binding_fields(f))),('nexus_oauth_v1.enrollment_locks',group)):
        cur.execute('SELECT NOT EXISTS(SELECT 1 FROM '+table+' WHERE binding_hash=%s)',(binding,));require(cur.fetchone()==(True,))
    revisions={}
    for name,assign,args in (('read','valid_until=%s',(t['A'],)),('write','valid_until=%s,create_authorized=TRUE,cancel_authorized=TRUE,reschedule_authorized=TRUE,refresh_authorized=TRUE',(t['A'],))):
        cur.execute('UPDATE '+TABLES[name]+' SET '+assign+' WHERE binding_hash=%s AND revision=%s RETURNING revision',(*args,ids[name],old[name][0]));new=cur.fetchone();require(new is not None and new[0]>old[name][0]);revisions[name]=new[0]
    scope.update({'source_ref':c['source_ref'],'config_revision':c['revision'],'config_digest':c['digest']})
    envelope=store._seal('operator-pilot-scope-v1',ids['scope'],scope)
    cur.execute('UPDATE '+TABLES['scope']+" SET revision=nextval('nexus_operator_pilot_scope_v1.revision_seq'),valid_until=%s,key_id=%s,nonce=%s,ciphertext=%s WHERE binding_hash=%s AND revision=%s RETURNING revision",(t['A'],*envelope,ids['scope'],s[0]));sr=cur.fetchone();require(sr is not None and sr[0]>s[0])
    replace_closed_window(cur,f['clinic_id'],run_id=run,expected_opens_at=window[0],expected_closes_at=window[1],expected_run_id=window[3],starts_at=t['T0'],actor_id=p['approved_by'],approval_id=p['approval_ref'],reason='Explicit finite pilot authorization; preserve historical evidence',approval_expires_at=t['approval_expires_at'])
    cur.execute("INSERT INTO nexus_pilot_refresh_v1.fences(group_id,clinic_id,run_id,generation,state,authority_until,read_refresh_authorized,write_refresh_authorized,refresh_ready_until,custodian_nonce) VALUES(%s,%s,%s,1,'RUNNING',%s,TRUE,TRUE,NULL,%s)",(group,f['clinic_id'],run,t['T1'],p['custodian_nonce']))
    columns='group_id,run_id,custodian_nonce,reference,policy_binding_hash,read_binding_hash,write_binding_hash,valid_from,approved_until,run_opens_at,run_closes_at,read_authorized,write_authorized,revoked,source_ref,config_revision,config_digest,approved_by,code_hash,deployment_ref,minimum_policy_revision,scope_revision,policy_ref,consent_ref,authority_valid_until'
    values=(group,run,p['custodian_nonce'],p['approval_ref'],ids['write'],group,vault._binding_fields(common.binding_fields(f)),t['P'],t['T1'],t['T0'],t['T1'],True,True,False,c['source_ref'],c['revision'],c['digest'],p['approved_by'],DIGEST,p['deployment_ref'],revisions['write'],sr[0],decoded.policy_ref,decoded.consent_ref,t['A'])
    cur.execute('INSERT INTO nexus_pilot_refresh_v1.private_approvals('+columns+') VALUES('+','.join(['%s']*len(values))+')',values)
    cur.execute('SELECT generation,state,owner_nonce,maintenance_until,authority_until,read_refresh_authorized,write_refresh_authorized,refresh_ready_until,custodian_nonce FROM nexus_pilot_refresh_v1.fences WHERE group_id=%s AND clinic_id=%s AND run_id=%s',(group,f['clinic_id'],run))
    require(cur.fetchone()==(1,'RUNNING',None,None,t['T1'],True,True,None,p['custodian_nonce']))
    cur.execute('SELECT '+columns+',execution_claim_nonce,execution_claimed_at FROM nexus_pilot_refresh_v1.private_approvals WHERE group_id=%s AND run_id=%s AND custodian_nonce=%s',(group,run,p['custodian_nonce']))
    require(cur.fetchone()==values+(None,None))
    after=capture(cur,ids)
    require(after['read'][0]==revisions['read'] and after['read'][1]==t['A'] and after['read'][2:]==r[2:])
    require(after['write'][0]==revisions['write'] and after['write'][1]==t['A'] and after['write'][2:4]==w[2:4] and after['write'][4:8]==(True,True,True,True) and after['write'][8:]==w[8:])
    require(after['scope'][0]==sr[0] and after['scope'][1]==t['A'] and after['scope'][2:4]==s[2:4] and store._open('operator-pilot-scope-v1',ids['scope'],after['scope'][4:])==scope)
    require(after['window'][:4]==(t['T0'],t['T1'],7200,run) and after['window'][4]==window[4])
    cur.execute('SELECT clock_timestamp()');validate_packet(p,cur.fetchone()[0])
    require(verify_applied_policies(cur)==(clinics,runs,groups))

def apply_once(env,packet,attempt_path,*,ack=None):
    """No automatic retries. Marker precedes connection; uncertainty is terminal."""
    require(ack==ACK)
    from recover import source_check
    import common
    source_check();validate_packet(packet,datetime.now(timezone.utc))
    require(env.get('RENDER_SERVICE_ID')=='srv-dbj8rk942hec73cb5beg' and env.get('RENDER_GIT_COMMIT')==CODE)
    path=Path(attempt_path);require(path.parent.stat().st_mode & 0o7777==0o700)
    fd=os.open(path,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)
    with os.fdopen(fd,'wb') as f:f.write(encode({'status':'ATTEMPT_CONSUMED','packet_sha256':sha(packet)}));f.flush();os.fsync(f.fileno())
    conn=None;committing=False
    try:
        dsn,user,_=common.configuration(env);require(user==OWNER)
        conn=common.connect_private(dsn)
        with conn.cursor() as cur:
            stage(cur,env,packet)
            committing=True;cur.execute('COMMIT');require(cur.statusmessage=='COMMIT')
        return {'status':'COMMIT_ACKNOWLEDGED','provider_called':False,'ready':False}
    except BaseException:
        if conn is not None and not committing:conn.rollback()
        return {'status':'RECONCILIATION_REQUIRED' if committing else 'ABORTED_NO_RETRY','provider_called':False,'ready':False}
    finally:
        if conn is not None:conn.close()

def capture_readonly(env,*,ack=None):
    """Returns PRIVATE metadata only; not an executable approved packet.
    Does not create references, times, run identity, consent or authority.
    """
    require(ack=='capture-finite-authority-preimage-readonly')
    from recover import source_check,verify_applied_policies
    import common
    source_check();dsn,f,sf,deps,vault,store,ids,group=dependencies(env)
    conn=common.connect_private(dsn,readonly=True)
    try:
        with conn.cursor() as cur:
            identity(cur,True);clinics,runs,groups=verify_applied_policies(cur)
            require(clinics==[f['clinic_id']] and groups==[group.hex()])
            old=capture(cur,ids)
            return {'preimages':{k:sha(v) for k,v in old.items()},'existing_revisions':{k:old[k][0] for k in ('read','write','scope')},'approval_granted':False,'scope_recovered':True}
    finally:
        try:conn.rollback()
        finally:conn.close()
