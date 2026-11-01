"""Fictitious disposable-only fixture. No production approval or provider I/O.
Target substitutions are explicit; SQL custody, policy pins, AEAD and CAS execute.
"""
import base64,copy,hashlib,json,sys,tempfile,types
from pathlib import Path
from datetime import timedelta
from unittest.mock import patch
import psycopg
from psycopg import sql
import test_activation_acl_pg as acl
from test_activation_acl_pg import acknowledge,validate,conn,owner,ROLE,OWNER,DSN,ident,insert
ROOT=Path(__file__).resolve().parents[2]
HERE=Path(__file__).resolve().parent
DATA=HERE/'final_activation'
APPROVER='nexus_pilot_config_approver_v1'
RUN='prep-'+'a'*32
CLINIC='nexus-piloto'
URI='postgresql://fixture_private_owner:fixture-local-only@127.0.0.1:55449/nexus_test'
EXTRA=('nexus_operator_v1','nexus_oauth_v1','nexus_google_write_oauth_v1','nexus_calendar_policy_v1','nexus_operator_pilot_scope_v1','nexus_service_config_admin_v1','nexus_approved_service_config_v1')

class TargetCursor:
    """Only target DB/TLS transport substitution; never synthesize query results."""
    def __init__(self,cursor):self.raw=cursor
    def __getattr__(self,key):return getattr(self.raw,key)
    def __enter__(self):return self
    def __exit__(self,*args):return self.raw.__exit__(*args)
    def execute(self,q,args=None):
        if isinstance(q,str):
            q=q.replace("current_database()='nexus_whatsapp_test_inbox'","current_database()='nexus_test'")
            for ssl in ('COALESCE((SELECT ssl FROM pg_stat_ssl WHERE pid=pg_backend_pid()),false)',
                        'COALESCE((SELECT ssl FROM pg_catalog.pg_stat_ssl WHERE pid=pg_backend_pid()),false)',
                        '(SELECT ssl FROM pg_catalog.pg_stat_ssl WHERE pid=pg_backend_pid())'):
                q=q.replace(ssl,"(current_setting('server_version_num')='160015')")
        self.raw.execute(q,args)
        return self

def load_source(name,path):
    spec=types.ModuleType(name);spec.__file__=str(path);sys.modules[name]=spec
    exec(compile(path.read_text(),str(path),'exec'),spec.__dict__)
    return spec

def verify_manifest():
    manifest=json.loads((HERE/'final_activation_pg_manifest.json').read_text())
    for name,digest in manifest['required_sha256'].items():
        if hashlib.sha256((ROOT/name).read_bytes()).hexdigest()!=digest:
            raise PermissionError('Final activation fixture source changed: '+name)

def reset_extra():
    acknowledge()
    verify_manifest()
    with conn() as c:
        validate(c)
        for schema in EXTRA:c.execute(sql.SQL('DROP SCHEMA IF EXISTS {} CASCADE').format(sql.Identifier(schema)))
        if c.execute('SELECT 1 FROM pg_roles WHERE rolname=%s',(APPROVER,)).fetchone():
            c.execute(sql.SQL('DROP OWNED BY {}; DROP ROLE {}').format(sql.Identifier(APPROVER),sql.Identifier(APPROVER)))
    acl.reset()  # Reuse guarded structural fixture only, not its eight cases.
    from nexus_adaptacao import google_operator_login_pg as login,google_oauth_pg_storage as oauth
    from nexus_adaptacao import google_oauth_write_vault_pg as write,google_calendar_read_policy_pg as read
    with owner() as c:
        validate(c,OWNER)
        for ddl in (login.SCHEMA_SQL,oauth.SCHEMA_SQL,'CREATE SCHEMA nexus_google_write_oauth_v1;'+write.SCHEMA_SQL,read.SCHEMA_SQL):c.execute(ddl)
        for name in ('operator_pilot_scope_v1.sql','google_service_config_admin_v1.sql','google_approved_service_config_v1.sql'):
            c.execute((ROOT/'nexus_integrado/sql'/name).read_text())
        # Exact expected baseline required by actual common.custody/fixed.custody.
        for schema in ('nexus_google_write_oauth_v1','nexus_operator_v1','nexus_google_write_policy_v1','nexus_calendar_policy_v1','nexus_operator_pilot_scope_v1'):
            c.execute(sql.SQL('GRANT USAGE ON SCHEMA {} TO {}').format(sql.Identifier(schema),sql.Identifier(ROLE)))
        tables=('nexus_google_write_oauth_v1.credentials','nexus_google_write_oauth_v1.credential_locks','nexus_operator_v1.principals','nexus_google_write_policy_v1.policies','nexus_calendar_policy_v1.policies','nexus_operator_pilot_scope_v1.scopes')
        for table in tables:c.execute(sql.SQL('GRANT SELECT ON {} TO {}').format(ident(table),sql.Identifier(ROLE)))
        for table in tables[:3]:
            cols=c.execute('SELECT attname FROM pg_attribute WHERE attrelid=%s::regclass AND attnum>0 AND NOT attisdropped ORDER BY attnum',(table,)).fetchall()
            c.execute(sql.SQL('GRANT INSERT ({}) ON {} TO {}').format(sql.SQL(',').join(sql.Identifier(r[0]) for r in cols),ident(table),sql.Identifier(ROLE)))
        c.execute('GRANT DELETE ON nexus_google_write_oauth_v1.credential_locks TO nexus_pilot_runtime_v1')
        c.execute('GRANT UPDATE(key_id) ON nexus_operator_v1.principals TO nexus_pilot_runtime_v1')
    # Exact existing installer creates role; temporary fixture-only CREATEROLE
    # permits owner execution, then is removed before every test/production helper.
    with conn() as c:validate(c);c.execute('ALTER ROLE fixture_private_owner CREATEROLE')
    try:
        with owner() as c:
            validate(c,OWNER);c.commit();c.autocommit=True
            raw=(ROOT/'nexus_integrado/sql/google_service_config_approver_v1.sql').read_text()
            assert 'nexus_whatsapp_test_inbox' in raw
            c.execute(raw.replace('nexus_whatsapp_test_inbox','nexus_test'))
    finally:
        with conn() as c:validate(c);c.execute('ALTER ROLE fixture_private_owner NOCREATEROLE')
    with conn() as c:
        validate(c);c.execute("ALTER ROLE nexus_pilot_config_approver_v1 LOGIN PASSWORD 'fixture-local-only'")

def approver():return psycopg.connect(DSN,user=APPROVER)

class Fixture:
    def __init__(self,test):
        reset_extra()
        import common,concrete_wiring
        self.common=common
        self.env={'NEXUS_META_POSTGRES_DSN':URI,
          'NEXUS_GOOGLE_ENCRYPTION_KEY_B64':base64.b64encode(b'e'*32).decode(),
          'NEXUS_GOOGLE_INDEX_KEY_B64':base64.b64encode(b'i'*32).decode(),
          'NEXUS_GOOGLE_BINDINGS_JSON':json.dumps([[common.fixed.OPERATOR,CLINIC,common.fixed.CALENDAR,'123456789']])}
        # Exact URI validation replaces only production locator, not user/role.
        def fixture_dsn(value):
            if value!=URI:raise PermissionError('Wrong fixture URI')
            return OWNER
        for obj,name,value in ((common.migrate,'DB','nexus_test'),(common.migrate,'validate_dsn',fixture_dsn)):
            p=patch.object(obj,name,value);p.start();test.addCleanup(p.stop)
        self.finite=load_source('finite_authorities',DATA/'finite_authorities.py')
        self.recover=load_source('recover',DATA/'recover.py')
        self.finite.OWNER=self.recover.OWNER=OWNER
        # Keep actual source_check(), but bind to exact checked-out fixture code.
        self.recover.IMPLEMENTATION_SHA=concrete_wiring.implementation_digest()
        self.finite.DIGEST=self.recover.IMPLEMENTATION_SHA
        _,self.fields,self.scope_fields,self.deps,self.vault,self.store,self.ids,self.group=self.finite.dependencies(self.env)
        with owner() as c:self.now=c.execute('SELECT clock_timestamp()').fetchone()[0]
        self.t0=self.now+timedelta(minutes=8);self.t1=self.t0+timedelta(hours=2);self.authority=self.t1+timedelta(seconds=90)
        from final_config_fixture import SyntheticConfigFixture
        self.config=SyntheticConfigFixture(owner,approver,self.store,self.fields,self.now)
        self.config.seed_identity()
        self.seed_authorities()
        self.install_scoped_acl()
        self.seed_pin(test)

    def seed_authorities(self):
        f=self.fields;s=self.scope_fields
        payload=self.common.fixed.payload_from_env(self.env)
        with owner() as c:
            insert(c,'nexus_calendar_policy_v1.policies',dict(binding_hash=self.ids['read'],valid_until=self.now-timedelta(days=1),read_authorized=True,clinic_consented=True,paused=False,revoked=False,**dict(zip(('key_id','nonce','ciphertext'),self.deps.cipher.seal('calendar-read-policy',self.ids['read'],json.dumps(payload).encode())))))
            ref=b'w'*32;wb=self.vault._binding_fields(self.common.binding_fields(f))
            insert(c,'nexus_google_write_oauth_v1.credentials',dict(binding_hash=wb,credential_ref=ref,enrollment_hash=b'n'*32,key_id='fixture',nonce=b'0'*12,ciphertext=b'not-a-token-never-decrypted'))
            insert(c,'nexus_oauth_v1.tokens',dict(binding_hash=self.group,key_id='fixture',nonce=b'0'*12,ciphertext=b'not-a-token-never-decrypted'))
            write={**f,'policy_ref':'fixture-existing-policy','consent_ref':'fixture-existing-consent','credential_ref':ref.hex()}
            insert(c,'nexus_google_write_policy_v1.policies',dict(binding_hash=self.ids['write'],valid_until=self.now-timedelta(days=1),write_enrollment_authorized=True,clinic_write_consented=True,create_authorized=False,refresh_authorized=True,cancel_authorized=False,reschedule_authorized=False,paused=False,revoked=False,**dict(zip(('key_id','nonce','ciphertext'),self.deps.cipher.seal('google-write-policy-v1',self.ids['write'],json.dumps(write).encode())))))
            # Scope config pins seeded after actual API approvals by prepare_packet.
            insert(c,'public.nexus_family_pilot_window',dict(clinic_id=CLINIC,opens_at=self.now-timedelta(minutes=20),closes_at=self.now-timedelta(minutes=15),duration_seconds=300))

    def install_scoped_acl(self):
        # Original scoped ACL uses fixed clinic, synthetic existing run/group.
        with patch.multiple(acl,CLINIC=CLINIC,RUN=RUN,GROUP=self.group):
            rendered=acl.rendered_acl
            def render(commit):return rendered(commit).replace("AND :'approved_clinic_id'='clinic'","AND :'approved_clinic_id'='nexus-piloto'")
            with patch.object(acl,'rendered_acl',render):
                result=acl.apply_acl()
        if result.returncode:raise AssertionError('Fixture scoped ACL installation failed: '+result.stderr[-1200:])

    def seed_pin(self,test):
        # Pin actual fixture deparse only once, before mutations. Same 18-policy
        # names/roles/commands as reviewed evidence; substituted synthetic group.
        original=json.loads((DATA/'policy_pin.json').read_text())
        with owner() as c:rows=c.execute(self.recover.POLICY_SQL,(ROLE,sorted({p['relation'] for p in original['policies']}))).fetchall()
        wanted={(p['relation'],p['polname']):p for p in original['policies']}
        if len(rows)!=18 or {(r[0],r[1]) for r in rows}!=set(wanted):raise AssertionError('Wrong fixture policies')
        for r in rows:
            p=wanted[r[0],r[1]]
            if (r[2],r[3],r[4],r[7:])!=(p['polcmd'],p['polpermissive'],p['runtime_only'],(True,True,True)):raise AssertionError('Policy shape/custody differs')
            p['expression_md5']=hashlib.md5(((r[5] or '')+'|'+(r[6] or '')).encode()).hexdigest()
        self.tmp=tempfile.TemporaryDirectory();test.addCleanup(self.tmp.cleanup)
        raw=json.dumps(original).encode();target=Path(self.tmp.name)/'policy_pin.json';target.write_bytes(raw)
        self.recover.__file__=str(Path(self.tmp.name)/'recover.py')
        # recover metadata hashes source file; identical reviewed source is copied.
        Path(self.recover.__file__).write_bytes((DATA/'recover.py').read_bytes())
        self.recover.POLICY_PIN_SHA=hashlib.sha256(raw).hexdigest()

    def prepare_packet(self):
        previous,current=self.config.approve_pair()
        scope={**self.scope_fields,'source_ref':current.source_ref,'config_revision':previous.revision,'config_digest':previous.config_digest,'max_age_seconds':60}
        with owner() as c:
            insert(c,'nexus_operator_pilot_scope_v1.scopes',dict(binding_hash=self.ids['scope'],valid_until=self.now-timedelta(days=1),enabled=True,revoked=False,**dict(zip(('key_id','nonce','ciphertext'),self.store._seal('operator-pilot-scope-v1',self.ids['scope'],scope)))))
            pre=self.finite.capture(c.cursor(),self.ids)
        self.packet=dict(code_sha=self.finite.CODE,implementation_sha256=self.finite.DIGEST,approval_ref='FICTITIOUS-FIXTURE-APPROVAL-NOT-PRODUCTION',approved_by='fixture-human',deployment_ref='fixture-no-deployment',custodian_nonce='c'*64,T0=self.t0.isoformat(),T1=self.t1.isoformat(),P=(self.now-timedelta(seconds=1)).isoformat(),A=self.authority.isoformat(),approval_expires_at=self.t0.isoformat(),config=dict(source_ref=current.source_ref,revision=current.revision,previous_revision=previous.revision,digest=current.config_digest),preimages={k:self.finite.sha(v) for k,v in pre.items()},operations={k:True for k in ('read','create','cancel','reschedule','refresh_read','refresh_write')})
        return self.packet

    def stage(self,c,packet=None):return self.finite.stage(TargetCursor(c.cursor()),self.env,packet or self.packet)
    def snapshot(self):
        with owner() as c:
            result={'authorities':self.finite.capture(c.cursor(),self.ids)}
            for name in ('fences','operations','private_approvals'):result[name]=c.execute('SELECT * FROM nexus_pilot_refresh_v1.'+name+' ORDER BY 1').fetchall()
            result['history']=c.execute('SELECT * FROM nexus_family_pilot_window_history ORDER BY run_id').fetchall()
            result['config']=c.execute('SELECT binding_hash,revision,source_ref FROM nexus_approved_service_config_v1.heads').fetchall()
            return result
