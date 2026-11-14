"""Explicitly authorized inert config-approver structure, fixed private test DB.

NOLOGIN role only: no password/membership, approval content, policy or provider.
Exactly one COMMIT; uncertainty is reconciled without retry. Ordinary runtime's
14 catalog postimages must remain exactly unchanged across the transaction.
"""
import hashlib
import json
import os
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
import apply_real_test_runtime_acl as common
scope=common.scope

SOURCE=scope.ROOT/'tools/twohour_pg_validation/activation/CURRENT_TARGET_CONFIG_APPROVER_STRUCTURE_REVIEW_ONLY.sql'
SHA='4d4b6e95e8ea4072d848bf1cf72bf0025c5dea00a7d084794b50927d443eb3c2'
FLAG='--owner-authorized-inert-config-approver-structure'


def verify(cur):
    cur.execute("SELECT NOT rolcanlogin AND NOT rolinherit AND NOT rolsuper AND NOT rolbypassrls AND NOT rolcreatedb AND NOT rolcreaterole AND NOT rolreplication FROM pg_roles WHERE rolname='nexus_pilot_config_approver_v1'")
    if cur.fetchone()!=(True,):raise PermissionError()
    cur.execute("SELECT NOT pg_has_role('nexus_pilot_runtime_v1','nexus_pilot_config_approver_v1','MEMBER') AND NOT EXISTS(SELECT 1 FROM nexus_service_config_admin_v1.grants) AND NOT has_table_privilege('nexus_pilot_runtime_v1','nexus_service_config_admin_v1.grants','SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER') AND NOT has_any_column_privilege('nexus_pilot_runtime_v1','nexus_service_config_admin_v1.grants','SELECT,INSERT,UPDATE,REFERENCES')")
    if cur.fetchone()!=(True,):raise PermissionError()
    cur.execute("SELECT prosecdef AND proowner=current_user::regrole AND proconfig=ARRAY['search_path=pg_catalog']::text[] FROM pg_proc WHERE oid='nexus_service_config_admin_v1.lock_grant_for_approval(bytea)'::regprocedure")
    if cur.fetchone()!=(True,):raise PermissionError()


def main():
    stage='authorization_and_source';con=None;commit_attempted=False
    result=dict(status='NOT_ATTEMPTED',retry_allowed=False,provider_called=False,pilot_started=False)
    try:
        if sys.argv[1:]!=[FLAG] or os.environ.get('RENDER_SERVICE_ID')!=scope.SERVICE:raise PermissionError()
        raw=SOURCE.read_bytes()
        if hashlib.sha256(raw).hexdigest()!=SHA:raise PermissionError()
        source=raw.decode()
        if not source.rstrip().endswith('ROLLBACK;') or source.count('\nBEGIN;\n')!=1:raise PermissionError()
        body=source.split('\nBEGIN;\n',1)[1].rstrip()[:-len('ROLLBACK;')]
        dsn=os.environ.pop('PILOT_DATABASE_ADMIN_DSN')
        for key in list(os.environ):
            if key.startswith(('PILOT_','NEXUS_')):os.environ.pop(key,None)
        import psycopg
        from psycopg.conninfo import conninfo_to_dict
        cfg=conninfo_to_dict(dsn)
        if (cfg.get('dbname')!=scope.DATABASE or cfg.get('user')!=scope.OWNER or
            cfg.get('host') not in ('dpg-dbqggalbedkc73dhkn30-a','dpg-dbqggalbedkc73dhkn30-a.virginia-postgres.render.com') or
            set(cfg)-{'dbname','user','host','port','password','sslmode'} or cfg.get('port','5432')!='5432'):raise PermissionError()
        stage='structure_transaction_before_commit'
        con=psycopg.connect(dsn,sslmode='require',require_auth='scram-sha-256',connect_timeout=5,
            autocommit=False,options='-c search_path=pg_catalog -c statement_timeout=10000 -c lock_timeout=1000')
        relations=common.targets((scope.ROOT/scope.ACL_PATH).read_text())
        with con.cursor() as cur:
            before=common.metadata(cur,relations)
            common.checked_group(cur,body)
            verify(cur)
            if common.metadata(cur,relations)!=before:raise PermissionError()
        stage='one_commit_attempt';commit_attempted=True;con.commit()
        stage='new_readonly_verification'
        with con.cursor() as cur:
            cur.execute('SET TRANSACTION READ ONLY')
            verify(cur)
            if common.metadata(cur,relations)!=before:raise PermissionError()
        con.rollback()
        result.update(status='INERT_CONFIG_APPROVER_STRUCTURE_COMMITTED_VERIFIED',
            role_can_login=False,password_created=False,approval_rows_created=False,
            ordinary_runtime_catalog_unchanged=True,runtime_relations_compared=14)
    except Exception as error:
        result.update(status='STATE_UNCONFIRMED_DO_NOT_RETRY' if commit_attempted else 'REFUSED_BEFORE_COMMIT',
            stage=stage,error_type=type(error).__name__,sqlstate=getattr(error,'sqlstate',None))
    finally:
        if con is not None:
            try:con.rollback();con.close()
            except Exception:result['status']='STATE_UNCONFIRMED_DO_NOT_RETRY'
    print('INERT_TEST_CONFIG_APPROVER_INSTALL '+json.dumps(result,sort_keys=True),flush=True)
    return 0 if result['status']=='INERT_CONFIG_APPROVER_STRUCTURE_COMMITTED_VERIFIED' else 1


if __name__=='__main__':raise SystemExit(main())
