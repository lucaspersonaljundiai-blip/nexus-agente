"""One owner-authorized ACL transaction for the existing private test target.

No provider, consent, credential renewal, scope provisioning or pilot activation.
The reviewed rollback-default SQL remains immutable. Its guarded statement
groups are executed in one Python transaction; any false guard raises before
the sole COMMIT. Ambiguous COMMIT/post-check failure must never be retried.
"""
import base64
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent))
import inspect_next_pilot_scope_plan as scope
import inspect_integrated_pilot_acl as catalog

EXPECTED_FINGERPRINT = 'e854966d13faf0ae06044c640589e4093a637c2c373a991753f97221dadf4bbe'
FLAG = '--owner-authorized-real-test-acl'
ROLE = 'nexus_pilot_runtime_v1'
GUARDS = ('approved_target_guard','scope_preimage_guard',
          'current_supplement_preimage_guard','effective_acl_postimage_guard',
          'final_catalog_acl_rls_guard')
PROTECTED = ('nexus_operator_v1.principals','nexus_oauth_v1.tokens',
    'nexus_oauth_v1.enrollment_locks','nexus_google_write_oauth_v1.credentials',
    'nexus_google_write_oauth_v1.credential_locks','nexus_calendar_policy_v1.policies',
    'nexus_google_write_policy_v1.policies','nexus_operator_pilot_scope_v1.scopes',
    'nexus_approved_service_config_v1.heads')


def compile_guard_groups(source, bindings):
    """Accept only this pinned script's limited psql guard grammar, not a SQL DSL."""
    from psycopg import sql
    if source.count('\nBEGIN;\n') != 1 or not source.rstrip().endswith('ROLLBACK;'):
        raise PermissionError('One default-rollback source required')
    body = source.split('\nBEGIN;\n',1)[1].rstrip()[:-len('ROLLBACK;')]
    for key, value in bindings.items():
        body = body.replace(":'"+key+"'", sql.Literal(value).as_string())
    groups = []
    while '\\gset' in body:
        query, tail = body.split('\\gset',1)
        alias = re.search(r'\bAS ([a-z_]+)\s*$',query)
        if alias is None:
            raise PermissionError('Missing guard alias')
        name = alias.group(1)
        pattern = (r'^\n\\if :'+re.escape(name)+r'\n\\else\n'
            r'(?:\\echo FINAL_CATALOG_GUARD_FAILED\n)?ROLLBACK;\n'
            r'SELECT 1/0 AS [a-z_]+;[^\n]*\n\\endif\n')
        match = re.match(pattern,tail)
        if match is None or '\\' in query or re.search(r":'[^']+'",query):
            raise PermissionError('Unexpected script grammar')
        groups.append((name,query+';'))
        body = tail[match.end():]
    if body.strip() or tuple(name for name,_ in groups) != GUARDS:
        raise PermissionError('Unexpected guard sequence or later mutation')
    return groups


def checked_group(cur, query):
    cur.execute(query)
    while cur.nextset():
        pass
    if cur.fetchone() != (True,) or cur.fetchone() is not None:
        raise PermissionError('Catalog guard refused')


def targets(source):
    return sorted(json.loads(re.search(r'\$final_acl\$(.*?)\$final_acl\$',source,re.S).group(1)))


def metadata(cur, relations):
    cur.execute('SET LOCAL search_path=pg_catalog')
    result = {}
    for relation in relations:
        schema, table = relation.split('.')
        cur.execute(catalog.table_query(), (ROLE,)*5+(schema,table))
        row = cur.fetchone()
        if row is None or row[0] is None:
            raise PermissionError('Missing catalog target')
        result[relation] = row[0]
    return result


def quiet(cur, captured, deadline):
    cur.execute("SELECT NOT EXISTS(SELECT 1 FROM public.nexus_family_pilot_window WHERE closes_at>%s AND opens_at<%s) AND clock_timestamp()<%s", (captured,deadline,deadline))
    if cur.fetchone() != (True,):
        raise PermissionError('Current or imminent test window')


def apply_in_transaction(cur, cipher, index, fields, source, expected_fingerprint):
    from psycopg import sql
    cur.execute("SET LOCAL lock_timeout='1s'; SET LOCAL statement_timeout='10s'; SET LOCAL transaction_timeout='30s'; SET LOCAL search_path=pg_catalog")
    cur.execute("SELECT clock_timestamp(),clock_timestamp()+interval '30 seconds'")
    captured, deadline = cur.fetchone()
    quiet(cur,captured,deadline)  # before any exclusive lock
    relations = targets(source)
    def names(items):
        return sql.SQL(',').join(sql.Identifier(*name.split('.')) for name in sorted(set(items)))
    cur.execute(sql.SQL('LOCK TABLE {} IN SHARE MODE NOWAIT').format(names(PROTECTED)))
    cur.execute(sql.SQL('LOCK TABLE {} IN ACCESS EXCLUSIVE MODE NOWAIT').format(names(relations+[
        'public.nexus_family_pilot_window','nexus_pilot_refresh_v1.private_approvals'])))
    quiet(cur,captured,deadline)  # rejects a window changed before lock acquisition
    inspection = scope.inspect(cur,cipher,index,fields)
    if (inspection['binding_eligible_for_acl_proposal'] is not True or
        not hmac.compare_digest(inspection['plan_fingerprint'] or '',expected_fingerprint)):
        raise PermissionError('Protected binding or plan changed')
    group = scope._binding(scope.VerifiedAccountBinding(fields['clinic_id'],fields['calendar_id'],fields['google_account']),index)
    groups = compile_guard_groups(source,dict(approved_clinic_id=fields['clinic_id'],
        approved_run_id=scope.RUN_ID,approved_group_hex=group.hex()))
    for _, query in groups:
        checked_group(cur,query)
    postimage = metadata(cur,relations)
    quiet(cur,captured,deadline)
    # Identity integrity allows preparing/installing inert ACL even if OAuth has
    # expired. It NEVER establishes current operational readiness (A505).
    return postimage, dict(proposal_binding_integrity_verified=True,
        operational_freshness_verified=all(inspection['checks'][k] for k in (
          'read_access_token_current','write_access_token_current',
          'read_policy_current_and_enabled','write_policy_current')),
        operational_ready=False, custody_approved=False, provider_called=False,
        pilot_started=False, plan_fingerprint=expected_fingerprint)


def main():
    stage='authorization_and_source'
    con=None
    commit_attempted=False
    result=dict(status='NOT_ATTEMPTED',retry_allowed=False,provider_called=False,pilot_started=False)
    try:
        if sys.argv[1:] != [FLAG] or os.environ.get('RENDER_SERVICE_ID') != scope.SERVICE:
            raise PermissionError()
        fields=scope.load_binding()
        raw=(scope.ROOT/scope.ACL_PATH).read_bytes()
        if hashlib.sha256(raw).hexdigest()!=scope.ACL_SHA256:
            raise PermissionError()
        dsn=os.environ.pop('PILOT_DATABASE_ADMIN_DSN')
        encryption=base64.b64decode(os.environ.pop('PILOT_BROWSER_ENCRYPTION_KEY_B64'),validate=True)
        index=base64.b64decode(os.environ.pop('PILOT_BROWSER_INDEX_KEY_B64'),validate=True)
        for name in list(os.environ):
            if name.startswith(('PILOT_','NEXUS_')):os.environ.pop(name,None)
        if len(encryption)!=32 or len(index)!=32 or hmac.compare_digest(encryption,index):raise ValueError()
        class Provider:
            def active(self):return 'render-v1',encryption
            def get(self,key_id):
                if key_id!='render-v1':raise ValueError()
                return encryption
        import psycopg
        from psycopg.conninfo import conninfo_to_dict
        cfg=conninfo_to_dict(dsn)
        if (cfg.get('dbname')!=scope.DATABASE or cfg.get('user')!=scope.OWNER or
            cfg.get('host') not in ('dpg-dbqggalbedkc73dhkn30-a','dpg-dbqggalbedkc73dhkn30-a.virginia-postgres.render.com') or
            set(cfg)-{'dbname','user','host','port','password','sslmode'} or cfg.get('port','5432')!='5432'):
            raise PermissionError()
        stage='locked_transaction_before_commit'
        con=psycopg.connect(dsn,sslmode='require',require_auth='scram-sha-256',connect_timeout=5,
            autocommit=False,options='-c search_path=pg_catalog -c statement_timeout=10000 -c lock_timeout=1000 -c idle_in_transaction_session_timeout=15000')
        with con.cursor() as cur:
            cur.execute("SELECT current_database()=%s AND current_user=%s AND session_user=current_user AND current_setting('server_version_num')::int BETWEEN 180000 AND 189999 AND (SELECT ssl FROM pg_stat_ssl WHERE pid=pg_backend_pid())",(scope.DATABASE,scope.OWNER))
            if cur.fetchone()!=(True,):raise PermissionError()
            postimage,checks=apply_in_transaction(cur,scope.EnvelopeCipher(Provider()),index,fields,raw.decode(),EXPECTED_FINGERPRINT)
        stage='one_commit_attempt'
        commit_attempted=True
        con.commit()
        stage='new_readonly_postcommit_verification'
        with con.cursor() as cur:
            cur.execute('SET TRANSACTION READ ONLY')
            if metadata(cur,targets(raw.decode()))!=postimage:
                raise PermissionError('Postcommit catalog changed')
            cur.execute('SELECT NOT EXISTS(SELECT 1 FROM nexus_pilot_refresh_v1.private_approvals)')
            if cur.fetchone()!=(True,):raise PermissionError()
            cur.execute('SELECT COALESCE(bool_and(create_authorized IS FALSE AND refresh_authorized IS FALSE AND cancel_authorized IS FALSE AND reschedule_authorized IS FALSE),true) FROM nexus_google_write_policy_v1.policies')
            if cur.fetchone()!=(True,):raise PermissionError()
        con.rollback()
        result.update(checks,status='REAL_TEST_ACL_COMMITTED_VERIFIED',relations_verified=14,rls_tables=10)
    except Exception as error:
        result.update(status='STATE_UNCONFIRMED_DO_NOT_RETRY' if commit_attempted else 'REFUSED_BEFORE_COMMIT',
            stage=stage,error_type=type(error).__name__,sqlstate=getattr(error,'sqlstate',None))
    finally:
        if con is not None:
            try:con.rollback();con.close()
            except Exception:result['status']='STATE_UNCONFIRMED_DO_NOT_RETRY'
    print('REAL_TEST_ACL_INSTALL '+json.dumps(result,sort_keys=True),flush=True)
    return 0 if result['status']=='REAL_TEST_ACL_COMMITTED_VERIFIED' else 1


if __name__=='__main__':raise SystemExit(main())
