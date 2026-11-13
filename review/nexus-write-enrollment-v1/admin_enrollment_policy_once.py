"""REVIEW ONLY. Administrative enrollment policy, NOT browser session authority.
No session is constructed or extended. Real login+CSRF remain mandatory at OAuth
begin/complete. Caller must pin approval digest after real explicit user approval.
No provider I/O.
Caller supplies authenticated approval reference, reviewed exact binding, private
key custody and readiness. None is inferred from an environment or HTTP request.
No command-line execution, credential generation, activation or retry.
"""
from datetime import datetime,timedelta,timezone
import hashlib,json
from psycopg.pq import TransactionStatus
from nexus_adaptacao.google_oauth_pg_storage import _digest,EnvelopeCipher

RUNTIME='nexus_pilot_runtime_v1'
KEYS=('operator_id','clinic_id','calendar_id','google_account','professional_id','unit_id')
TABLES=('intents','credential_locks','credentials')

def require(ok):
    if not ok:raise PermissionError('Enrollment preparation guard rejected')


# Exact reviewed05 baseline; column existence and privileges are both pinned.
_POLICY_COLUMNS=('binding_hash','revision','valid_until','write_enrollment_authorized',
 'clinic_write_consented','create_authorized','refresh_authorized','paused','revoked','key_id','nonce','ciphertext')
_COLUMNS={
 'nexus_google_write_policy_v1.policies':_POLICY_COLUMNS,
 'nexus_google_write_oauth_v1.intents':('state_hash','context_hash','expires_at','key_id','nonce','ciphertext'),
 'nexus_google_write_oauth_v1.credential_locks':('binding_hash','owner_hash'),
 'nexus_google_write_oauth_v1.credentials':('binding_hash','credential_ref','enrollment_hash','key_id','nonce','ciphertext')}
_BASE_SELECT={
 'nexus_google_write_policy_v1.policies':set(_POLICY_COLUMNS),
 'nexus_google_write_oauth_v1.intents':set(),
 'nexus_google_write_oauth_v1.credential_locks':{'binding_hash'},
 'nexus_google_write_oauth_v1.credentials':set(_COLUMNS['nexus_google_write_oauth_v1.credentials'])}

def _effective_acl(c,*,expected_owner,enrollment):
    """Fail closed on preexisting/default/PUBLIC/column or grant-option excess."""
    for schema in ('nexus_google_write_policy_v1','nexus_google_write_oauth_v1'):
        c.execute('SELECT pg_get_userbyid(nspowner) FROM pg_namespace WHERE nspname=%s',(schema,))
        require(c.fetchone()==(expected_owner,))
        for privilege,wanted in (('USAGE',True),('CREATE',False),('USAGE WITH GRANT OPTION',False),('CREATE WITH GRANT OPTION',False)):
            c.execute('SELECT has_schema_privilege(%s,%s,%s)',(RUNTIME,schema,privilege));require(c.fetchone()==(wanted,))
    for rel,expected_columns in _COLUMNS.items():
        c.execute('SELECT oid,relkind,pg_get_userbyid(relowner),relrowsecurity,relforcerowsecurity FROM pg_class WHERE oid=%s::regclass',(rel,))
        row=c.fetchone();require(row is not None and row[1:]==('r',expected_owner,False,False))
        oid=row[0]
        c.execute('SELECT attname,attnum FROM pg_attribute WHERE attrelid=%s AND attnum>0 AND NOT attisdropped ORDER BY attnum',(oid,))
        columns=c.fetchall();require({x[0] for x in columns}==set(expected_columns))
        mutable=enrollment and rel.startswith('nexus_google_write_oauth_v1.')
        for column,number in columns:
            for privilege in ('SELECT','INSERT','UPDATE','REFERENCES'):
                wanted=(privilege=='SELECT' and (column in _BASE_SELECT[rel] or mutable and rel.endswith(('.intents','.credential_locks')))) or (privilege=='INSERT' and mutable)
                c.execute('SELECT has_column_privilege(%s,%s,%s,%s)',(RUNTIME,oid,number,privilege));require(c.fetchone()==(wanted,))
                c.execute('SELECT has_column_privilege(%s,%s,%s,%s)',(RUNTIME,oid,number,privilege+' WITH GRANT OPTION'));require(c.fetchone()==(False,))
        for privilege in ('DELETE','TRUNCATE','TRIGGER','MAINTAIN'):
            wanted=bool(mutable and privilege=='DELETE' and rel.endswith(('.intents','.credential_locks')))
            c.execute('SELECT has_table_privilege(%s,%s,%s)',(RUNTIME,oid,privilege));require(c.fetchone()==(wanted,))
            c.execute('SELECT has_table_privilege(%s,%s,%s)',(RUNTIME,oid,privilege+' WITH GRANT OPTION'));require(c.fetchone()==(False,))
    for privilege in ('SELECT','UPDATE','USAGE'):
        for suffix in ('',' WITH GRANT OPTION'):
            c.execute('SELECT has_sequence_privilege(%s,%s,%s)',(RUNTIME,'nexus_google_write_policy_v1.revision_seq',privilege+suffix));require(c.fetchone()==(False,))

def approval_digest(approved_binding,enrollment_reference,approval_reference,valid_until):
    data={'binding':approved_binding,'enrollment_reference':enrollment_reference,
        'approval_reference':approval_reference,'valid_until':valid_until.isoformat(),
        'enrollment':True,'create':False,'refresh':False,'version':'admin-enrollment-v1'}
    return hashlib.sha256(json.dumps(data,sort_keys=True,separators=(',',':')).encode()).hexdigest()

def payload(*,approved_binding,enrollment_reference,approval_reference,index_key,cipher):
    require(type(cipher) is EnvelopeCipher and type(index_key) is bytes and len(index_key)==32)
    require(type(approved_binding) is dict and set(approved_binding)==set(KEYS))
    values={k:approved_binding[k] for k in KEYS}
    for x in [*values.values(),enrollment_reference,approval_reference]:
        require(type(x) is str and 1<=len(x)<=250 and all(33<=ord(c)<=126 for c in x))
    # Exact documented vault reference algorithm, without inventing a browser context.
    vault_binding=_digest(index_key,'write-credential-binding-v1',[values[k] for k in KEYS[:4]])
    enrollment=_digest(index_key,'write-enrollment-metadata-v1',[enrollment_reference])
    ref=_digest(index_key,'write-credential-reference-v1',[vault_binding.hex(),enrollment.hex()]).hex()
    locator=_digest(index_key,'google-write-policy-binding-v1',[values[k] for k in KEYS])
    policy_ref='enrollment-'+hashlib.sha256(enrollment_reference.encode()).hexdigest()
    data={**values,'policy_ref':policy_ref,'consent_ref':approval_reference,'credential_ref':ref}
    envelope=cipher.seal('google-write-policy-v1',locator,json.dumps(data,separators=(',',':')).encode())
    require(json.loads(cipher.open('google-write-policy-v1',locator,envelope))==data)
    return locator,envelope,ref

def apply_once(conn,*,approved_binding,enrollment_reference,expected_approval_digest,
        approval_reference,index_key,cipher,expected_database,expected_owner,expected_server,
        expected_port,valid_until,confirmed=False,prerequisites_ready=False):
    require(confirmed is True and prerequisites_ready is True and conn.autocommit is True and conn.info.transaction_status==TransactionStatus.IDLE)
    require(type(valid_until) is datetime and valid_until.tzinfo is not None)
    require(type(expected_approval_digest) is str and expected_approval_digest==approval_digest(approved_binding,enrollment_reference,approval_reference,valid_until))
    locator,envelope,ref=payload(approved_binding=approved_binding,enrollment_reference=enrollment_reference,approval_reference=approval_reference,index_key=index_key,cipher=cipher)
    with conn.transaction():
        with conn.cursor() as c:
            c.execute('SET LOCAL search_path=pg_catalog,public')
            c.execute("SET LOCAL lock_timeout='2s'");c.execute("SET LOCAL statement_timeout='20s'")
            c.execute('SELECT current_database(),current_user,session_user,host(inet_server_addr()),inet_server_port(),pg_get_userbyid(datdba),current_setting(\'server_version_num\')::int FROM pg_database WHERE datname=current_database()')
            row=c.fetchone();require(row[:6]==(expected_database,expected_owner,expected_owner,expected_server,expected_port,expected_owner) and 180000<=row[6]<190000)
            c.execute('SELECT rolsuper,rolcreaterole,rolcreatedb,rolreplication,rolbypassrls FROM pg_roles WHERE rolname=%s',(RUNTIME,));require(c.fetchone()==(False,)*5)
            c.execute('SELECT 1 FROM pg_auth_members m JOIN pg_roles r ON m.member=r.oid WHERE r.rolname=%s',(RUNTIME,));require(c.fetchone() is None)
            c.execute("SELECT pg_advisory_xact_lock(hashtextextended('nexus-write-enrollment-once-v1',0))")
            c.execute('SELECT clock_timestamp()');now=c.fetchone()[0]
            require(now<valid_until<=now+timedelta(hours=2))
            _effective_acl(c,expected_owner=expected_owner,enrollment=False)
            # First enrollment only; never overwrite a policy or credential.
            for rel in ('nexus_google_write_policy_v1.policies',*[f'nexus_google_write_oauth_v1.{t}' for t in TABLES]):
                c.execute('SELECT 1 FROM '+rel+' LIMIT 1');require(c.fetchone() is None)
            # No runtime policy writes, ownership or schema modification allowed.
            for schema in ('nexus_google_write_policy_v1','nexus_google_write_oauth_v1'):
                c.execute("SELECT has_schema_privilege(%s,%s,'CREATE')",(RUNTIME,schema));require(c.fetchone()==(False,))
            for rel in ('nexus_google_write_policy_v1.policies',*[f'nexus_google_write_oauth_v1.{t}' for t in TABLES]):
                c.execute('SELECT pg_get_userbyid(relowner) FROM pg_class WHERE oid=%s::regclass',(rel,));require(c.fetchone()==(expected_owner,))
            for rel in ('nexus_google_write_policy_v1.policies','nexus_google_write_oauth_v1.credentials'):
                for privilege in ('UPDATE','DELETE','TRUNCATE','TRIGGER','MAINTAIN'):
                    c.execute('SELECT has_table_privilege(%s,%s,%s)',(RUNTIME,rel,privilege));require(c.fetchone()==(False,))
                c.execute("SELECT has_any_column_privilege(%s,%s,'UPDATE')",(RUNTIME,rel));require(c.fetchone()==(False,))
            c.execute('GRANT SELECT,INSERT,DELETE ON nexus_google_write_oauth_v1.intents,nexus_google_write_oauth_v1.credential_locks TO nexus_pilot_runtime_v1')
            c.execute('GRANT INSERT ON nexus_google_write_oauth_v1.credentials TO nexus_pilot_runtime_v1')
            _effective_acl(c,expected_owner=expected_owner,enrollment=True)
            c.execute('SELECT clock_timestamp()');fresh=c.fetchone()[0]
            require(now<=fresh<valid_until<=now+timedelta(hours=2))
            # SELECT credentials was separately approved/applied in05. Never broaden it here.
            c.execute('INSERT INTO nexus_google_write_policy_v1.policies(binding_hash,revision,valid_until,write_enrollment_authorized,clinic_write_consented,create_authorized,refresh_authorized,paused,revoked,key_id,nonce,ciphertext) VALUES(%s,1,%s,true,true,false,false,false,false,%s,%s,%s) RETURNING revision,create_authorized,refresh_authorized', (locator,valid_until,*envelope))
            row=c.fetchone();require(type(row[0]) is int and row[0]>0 and row[1:]==(False,False))
    require(conn.info.transaction_status==TransactionStatus.IDLE)
    return {'committed':True,'enrollment_only':True,'create':False,'refresh':False,'external_calls':False}
