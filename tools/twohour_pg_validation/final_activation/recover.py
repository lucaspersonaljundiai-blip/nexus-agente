"""Private READ ONLY recovery. No CLI, new run, DDL, authority or provider call.
Only an explicitly acknowledged call uses caller-supplied private environment.
"""
import hashlib,json,os,re,stat
from dataclasses import dataclass,field
from datetime import datetime
from pathlib import Path

CODE_SHA='bf3df0d12871189fb7b28353a1f372cc0fb36678'
IMPLEMENTATION_SHA='189543ed8376e95e5038451c5534e500420bb4c1929c102483201b7285e1cadc'
POLICY_PIN_SHA='ba987a2e9f5c273ce9e947d5d118890416fdd1d59cbbd0d0917e09a64c2b914e'
ACK='recover-existing-applied-scope-readonly-no-new-run'
ROLE='nexus_pilot_runtime_v1';OWNER='nexus_whatsapp_test_inbox_user'
POLICY_SQL="""SELECT n.nspname||'.'||c.relname,p.polname,p.polcmd,p.polpermissive,
 p.polroles=ARRAY[(SELECT oid FROM pg_catalog.pg_roles WHERE rolname=%s)],
 pg_get_expr(p.polqual,p.polrelid),pg_get_expr(p.polwithcheck,p.polrelid),
 c.relowner=(SELECT oid FROM pg_catalog.pg_roles WHERE rolname=current_user),
 c.relrowsecurity,NOT c.relforcerowsecurity
 FROM pg_catalog.pg_policy p JOIN pg_catalog.pg_class c ON c.oid=p.polrelid
 JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
 WHERE n.nspname||'.'||c.relname=ANY(%s) ORDER BY 1,2"""
TABLES=('nexus_service_config_admin_v1.grants','nexus_approved_service_config_v1.heads',
'nexus_approved_service_config_v1.revisions','nexus_calendar_policy_v1.policies',
'nexus_google_write_policy_v1.policies','nexus_operator_pilot_scope_v1.scopes',
'public.nexus_family_pilot_window','nexus_pilot_refresh_v1.fences',
'nexus_pilot_refresh_v1.operations','nexus_pilot_refresh_v1.private_approvals')

def sha(raw):return hashlib.sha256(raw).hexdigest()
def _json_default(value):
    if isinstance(value,datetime):return value.isoformat()
    raise TypeError('Metadata type unavailable')
def encode(data):return json.dumps(data,sort_keys=True,separators=(',',':'),default=_json_default).encode()
@dataclass(frozen=True,repr=False)
class Recovered:
    scope:dict=field(repr=False)
    metadata:dict=field(repr=False)
    def __repr__(self):return 'Recovered(<private redacted>)'
    def summary(self):
        return {'scope_recovered':True,'metadata_only':True,'read_only':True,
          'config_admin_relation_present':self.metadata['presence'][TABLES[0]],
          'private_preimage_sha256':sha(encode({'scope':self.scope,'metadata':self.metadata})),
          'authorization_granted':False}

def source_check():
    from concrete_wiring import implementation_digest
    if implementation_digest()!=IMPLEMENTATION_SHA:raise PermissionError('Exact published implementation required')

def pins():
    raw=Path(__file__).with_name('policy_pin.json').read_bytes()
    if sha(raw)!=POLICY_PIN_SHA:raise PermissionError('Policy evidence changed')
    value=json.loads(raw)['policies']
    if len(value)!=18:raise PermissionError('Exact policy evidence required')
    return value

def verify_applied_policies(cur):
    """Same-cursor SELECT-only recheck for a separately guarded activation CAS.

    Does not claim cursor/transaction authorization; recover() checks READ ONLY.
    CAS caller must independently prove its own target, locks and write authority.
    """
    source_check()
    expected=pins();targets=sorted({p['relation'] for p in expected})
    cur.execute(POLICY_SQL,(ROLE,targets));rows=cur.fetchall()
    seen={};fence=None
    for row in rows:
        if len(row)!=10 or row[7:]!=(True,True,True):raise PermissionError('Policy custody changed')
        rel,name,cmd,permissive,runtime,qual,check=row[:7]
        if (rel,name) in seen:raise PermissionError('Duplicate policy')
        md5=hashlib.md5(((qual or '')+'|'+(check or '')).encode()).hexdigest()
        seen[(rel,name)]=(cmd,permissive,runtime,md5)
        if (rel,name)==('nexus_pilot_refresh_v1.fences','pilot_runtime_fence_read'):fence=qual
    wanted={(p['relation'],p['polname']):(p['polcmd'],p['polpermissive'],p['runtime_only'],p['expression_md5']) for p in expected}
    if seen!=wanted:raise PermissionError('Applied policy expressions changed')
    # Exact expression MD5 was verified BEFORE extracting any scoped constants.
    # PostgreSQL 16 deparse literals; accept only the already-applied prep shape.
    clinics=re.findall(r"\bclinic_id = '([^']+)'::text",fence or '')
    runs=re.findall(r"\brun_id = '(prep-[0-9a-f]{32})'::text",fence or '')
    groups=re.findall(r"\bgroup_id = decode\('([0-9a-f]{64})'::text, 'hex'::text\)",fence or '')
    if clinics!=['nexus-piloto'] or len(runs)!=1 or len(groups)!=1:raise PermissionError('Applied scope shape unavailable')
    return clinics,runs,groups

def recover(env,cur):
    import common
    from nexus_adaptacao.google_oauth_backend_http import VerifiedAccountBinding
    from nexus_adaptacao.google_oauth_pg_storage import _binding,_digest
    source_check()
    dsn,user,fields=common.configuration(env)
    if user!=OWNER or fields['clinic_id']!='nexus-piloto':raise PermissionError('Private target mismatch')
    cur.execute("SELECT current_database()='nexus_whatsapp_test_inbox',current_user=%s,session_user=current_user,current_setting('transaction_read_only')='on',COALESCE((SELECT ssl FROM pg_catalog.pg_stat_ssl WHERE pid=pg_backend_pid()),false),current_setting('server_version_num')='160015'",(OWNER,))
    if cur.fetchone()!=(True,)*6:raise PermissionError('Read-only identity/TLS required')
    clinics,runs,groups=verify_applied_policies(cur)
    def deny_connect():raise PermissionError('Dependency connection forbidden')
    deps,vault,store=common.dependencies(env,dsn,deny_connect)
    group=_binding(VerifiedAccountBinding(fields['clinic_id'],fields['calendar_id'],fields['google_account']),deps.index_key)
    if group.hex()!=groups[0]:raise PermissionError('Recovered group differs from READ binding')
    policy=_digest(deps.index_key,'google-write-policy-binding-v1',[fields[k] for k in common.POLICY_KEYS])
    read_policy=_digest(deps.index_key,'calendar-read-policy-binding',[fields[k] for k in common.KEYS])
    scopefields=dict(fields,service_id='consulta-piloto')
    scopehash=store._index('operator-pilot-scope-v1',[scopefields[k] for k in ('operator_id','clinic_id','calendar_id','google_account','service_id','professional_id','unit_id')])
    confighash=store._index('approved-service-config-v1',[scopefields[k] for k in ('clinic_id','calendar_id','service_id','professional_id','unit_id')])
    adminfields=dict(scopefields,issuer='https://accounts.google.com',subject=fields['google_account'])
    from nexus_adaptacao.google_service_config_admin_pg import _PURPOSE as ADMIN_PURPOSE,_BINDING_FIELDS as ADMIN_FIELDS
    adminhash=store._index(ADMIN_PURPOSE,[adminfields[k] for k in ADMIN_FIELDS])
    cur.execute('SELECT clock_timestamp()');now=cur.fetchone()[0]
    present={}
    for name in TABLES:
        cur.execute('SELECT to_regclass(%s) IS NOT NULL,(SELECT c.relowner=(SELECT oid FROM pg_catalog.pg_roles WHERE rolname=current_user) FROM pg_catalog.pg_class c WHERE c.oid=to_regclass(%s))',(name,name))
        row=cur.fetchone()
        if row not in ((False,None),(True,True)):raise PermissionError('Metadata relation custody mismatch')
        present[name]=row[0]
    metadata={'database_now':now,'presence':present,'rows':{}}
    queries={
      'config_admin_grant':(TABLES[0],'SELECT revision,valid_from,valid_until,permission_enabled,paused,revoked FROM nexus_service_config_admin_v1.grants WHERE binding_hash=%s',(adminhash,)),
      'read_policy':(TABLES[3],'SELECT revision,valid_until,read_authorized,clinic_consented,paused,revoked FROM nexus_calendar_policy_v1.policies WHERE binding_hash=%s',(read_policy,)),
      'write_policy':(TABLES[4],'SELECT revision,valid_until,write_enrollment_authorized,clinic_write_consented,create_authorized,refresh_authorized,cancel_authorized,reschedule_authorized,paused,revoked FROM nexus_google_write_policy_v1.policies WHERE binding_hash=%s',(policy,)),
      'scope':(TABLES[5],'SELECT revision,valid_until,enabled,revoked FROM nexus_operator_pilot_scope_v1.scopes WHERE binding_hash=%s',(scopehash,)),
      'window':(TABLES[6],'SELECT opens_at,closes_at,duration_seconds,active_run_id FROM public.nexus_family_pilot_window WHERE clinic_id=%s',(clinics[0],)),
      'fence':(TABLES[7],'SELECT generation,state,authority_until,read_refresh_authorized,write_refresh_authorized,refresh_ready_until FROM nexus_pilot_refresh_v1.fences WHERE group_id=%s AND clinic_id=%s AND run_id=%s',(group,clinics[0],runs[0])),
      'inflight':(TABLES[8],'SELECT count(*) FROM nexus_pilot_refresh_v1.operations WHERE group_id=%s',(group,)),
      'private_approval':(TABLES[9],'SELECT valid_from,approved_until,run_opens_at,run_closes_at,read_authorized,write_authorized,revoked,config_revision,minimum_policy_revision,scope_revision,authority_valid_until FROM nexus_pilot_refresh_v1.private_approvals WHERE group_id=%s AND run_id=%s',(group,runs[0]))}
    for name,(table,sql,args) in queries.items():
        if present[table]:cur.execute(sql,args);metadata['rows'][name]=cur.fetchall()
        else:metadata['rows'][name]=None
    if present[TABLES[1]] and present[TABLES[2]]:
        cur.execute('SELECT h.source_ref,h.revision,h.revoked_at,r.config_digest,r.valid_from,r.valid_until FROM nexus_approved_service_config_v1.heads h JOIN nexus_approved_service_config_v1.revisions r ON (r.binding_hash,r.revision)=(h.binding_hash,h.revision) WHERE h.binding_hash=%s',(confighash,))
        # Digest bytea is metadata, not ciphertext; encode safely for private JSON.
        metadata['rows']['config']=[tuple(v.hex() if isinstance(v,(bytes,memoryview)) else v for v in row) for row in cur.fetchall()]
    else:metadata['rows']['config']=None
    source_check()
    return Recovered({'clinic_id':clinics[0],'run_id':runs[0],'group_hex':groups[0],
        'published_code_sha':CODE_SHA,'implementation_sha256':IMPLEMENTATION_SHA,
        'policy_manifest_sha256':POLICY_PIN_SHA,'recovery_helper_sha256':sha(Path(__file__).read_bytes())},metadata)

def save_private(result,path):
    if type(result) is not Recovered:raise PermissionError('Recovered private metadata required')
    path=Path(path).absolute();parent=path.parent.lstat()
    if not stat.S_ISDIR(parent.st_mode) or parent.st_uid!=os.geteuid() or parent.st_mode&0o077:
        raise PermissionError('Private 0700 output directory required')
    raw=encode({'scope':result.scope,'metadata':result.metadata})
    fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
    try:
        with os.fdopen(fd,'wb',closefd=False) as stream:stream.write(raw);stream.flush();os.fsync(fd)
    finally:os.close(fd)
    return result.summary()

def run(env,*,output,ack=None):
    if ack!=ACK:raise PermissionError('Explicit private READ ONLY recovery required')
    import common
    from transaction_guard import require_transactional
    source_check();dsn,user,fields=common.configuration(env)
    if user!=OWNER or fields['clinic_id']!='nexus-piloto':raise PermissionError('Private target mismatch')
    conn=common.connect_private(dsn,readonly=True)
    try:
        require_transactional(conn,idle=True)
        with conn.cursor() as cur:result=recover(env,cur)
        conn.rollback();require_transactional(conn,idle=True)
    except Exception:
        try:conn.rollback()
        finally:conn.close()
        raise PermissionError('Private metadata recovery denied; no new run') from None
    conn.close()
    return save_private(result,output)
