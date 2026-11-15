"""Bounded private catalog/policy readiness only; no grants, rows or provider."""
import base64
import hmac
import json
import os
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
import inspect_next_pilot_scope_plan as scope


def main():
    con=None;stage='inputs'
    result=dict(status='NOT_VERIFIED',read_only=True,provider_called=False,pilot_started=False)
    try:
        if sys.argv[1:]!=['--inspect-test-configuration-only'] or os.environ.get('RENDER_SERVICE_ID')!=scope.SERVICE:raise PermissionError()
        fields=scope.load_binding()
        dsn=os.environ.pop('PILOT_DATABASE_ADMIN_DSN')
        key=base64.b64decode(os.environ.pop('PILOT_BROWSER_ENCRYPTION_KEY_B64'),validate=True)
        index=base64.b64decode(os.environ.pop('PILOT_BROWSER_INDEX_KEY_B64'),validate=True)
        for name in list(os.environ):
            if name.startswith(('PILOT_','NEXUS_')):os.environ.pop(name,None)
        if len(key)!=32 or len(index)!=32 or hmac.compare_digest(key,index):raise ValueError()
        class Provider:
            def active(self):return 'render-v1',key
            def get(self,name):
                if name!='render-v1':raise ValueError()
                return key
        import psycopg
        from psycopg.conninfo import conninfo_to_dict
        cfg=conninfo_to_dict(dsn)
        if (cfg.get('dbname')!=scope.DATABASE or cfg.get('user')!=scope.OWNER or
            cfg.get('host') not in ('dpg-dbqggalbedkc73dhkn30-a','dpg-dbqggalbedkc73dhkn30-a.virginia-postgres.render.com') or
            set(cfg)-{'dbname','user','host','port','password','sslmode'} or cfg.get('port','5432')!='5432'):raise PermissionError()
        stage='read_only_catalog'
        con=psycopg.connect(dsn,sslmode='require',require_auth='scram-sha-256',connect_timeout=5,autocommit=False,
            options='-c default_transaction_read_only=on -c search_path=pg_catalog -c statement_timeout=5000 -c lock_timeout=1000')
        with con.cursor() as cur:
            cur.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY')
            cur.execute("SELECT current_database()=%s AND current_user=%s AND session_user=current_user AND current_setting('transaction_read_only')='on' AND (SELECT ssl FROM pg_stat_ssl WHERE pid=pg_backend_pid())",(scope.DATABASE,scope.OWNER))
            if cur.fetchone()!=(True,):raise PermissionError()
            identity=scope.inspect(cur,scope.EnvelopeCipher(Provider()),index,fields)
            result['binding_integrity_verified']=identity['binding_eligible_for_acl_proposal']
            cur.execute("SELECT rolcreaterole FROM pg_roles WHERE rolname=current_user")
            result['private_owner_can_create_role']=cur.fetchone()==(True,)
            cur.execute("SELECT rolcanlogin,rolinherit,rolsuper,rolbypassrls,rolcreaterole,rolcreatedb FROM pg_roles WHERE rolname='nexus_pilot_config_approver_v1'")
            role=cur.fetchone()
            result['dedicated_approver_role_exists']=role is not None
            result['dedicated_approver_can_login']=bool(role and role[0] is True)
            result['dedicated_approver_role_flags_safe']=bool(role and role[1:]==(False,False,False,False,False))
            cur.execute("SELECT to_regprocedure('nexus_service_config_admin_v1.lock_grant_for_approval(bytea)') IS NOT NULL")
            result['protected_grant_lock_function_exists']=cur.fetchone()==(True,)
            store=scope.PostgresOperatorLoginStore(scope.forbidden_connect,scope.EnvelopeCipher(Provider()),index_key=index)
            grant=dict(issuer='https://accounts.google.com',subject=fields['google_account'],operator_id=fields['operator_id'],
                clinic_id=fields['clinic_id'],calendar_id=fields['calendar_id'],service_id='consulta-piloto',professional_id='profissional-piloto',unit_id='unidade-piloto')
            locator=store._index('service-config-administrator-v1',list(grant.values()))
            cur.execute("SELECT to_regnamespace('nexus_service_config_admin_v1') IS NOT NULL,to_regclass('nexus_service_config_admin_v1.grants') IS NOT NULL")
            namespace_exists,table_exists=cur.fetchone()
            result['config_grant_schema_exists']=namespace_exists
            result['config_grant_table_exists']=table_exists
            row=None
            if table_exists:
                cur.execute('SELECT permission_enabled,paused,revoked,valid_until>clock_timestamp() FROM nexus_service_config_admin_v1.grants WHERE binding_hash=%s',(locator,))
                row=cur.fetchone()
            result['scoped_config_grant_exists']=row is not None
            result['scoped_config_grant_current_enabled']=row==(True,False,False,True)
            result['ordinary_runtime_cannot_issue_config_grants']=None
            if table_exists:
                cur.execute("SELECT NOT has_table_privilege('nexus_pilot_runtime_v1','nexus_service_config_admin_v1.grants','INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER') AND NOT has_any_column_privilege('nexus_pilot_runtime_v1','nexus_service_config_admin_v1.grants','INSERT,UPDATE,REFERENCES')")
                result['ordinary_runtime_cannot_issue_config_grants']=cur.fetchone()==(True,)
            ph=scope._digest(index,'google-write-policy-binding-v1',list(dict(fields,professional_id='profissional-piloto',unit_id='unidade-piloto').values()))
            cur.execute('SELECT write_enrollment_authorized,clinic_write_consented,paused,revoked,valid_until>clock_timestamp(),create_authorized,refresh_authorized,cancel_authorized,reschedule_authorized FROM nexus_google_write_policy_v1.policies WHERE binding_hash=%s',(ph,))
            row=cur.fetchone()
            names=('write_enrollment_authorized','clinic_write_consented','write_policy_paused','write_policy_revoked','write_policy_current','create_authorized','refresh_authorized','cancel_authorized','reschedule_authorized')
            result['write_policy']={name:bool(row and row[i] is True) for i,name in enumerate(names)}
            sh=store._index('subject',['https://accounts.google.com',fields['google_account']])
            cur.execute("SELECT EXISTS(SELECT 1 FROM nexus_operator_v1.sessions WHERE subject_hash=%s AND revoked IS FALSE AND expires_at>clock_timestamp()+interval '15 minutes')",(sh,))
            result['approved_operator_session_has_15min_margin']=cur.fetchone()==(True,)
            result['operator_scope_exists']=identity['scope_rows_exist']
            result['service_configuration_exists']=identity['service_config_heads_exist']
        con.rollback();result['status']='READ_ONLY_CONFIGURATION_READINESS_INSPECTED'
    except Exception as error:
        result.update(stage=stage,error_type=type(error).__name__,sqlstate=getattr(error,'sqlstate',None))
    finally:
        if con is not None:
            try:con.rollback();con.close()
            except Exception:result['status']='NOT_VERIFIED'
    print('TEST_CONFIGURATION_READINESS '+json.dumps(result,sort_keys=True),flush=True)
    return 0 if result['status']=='READ_ONLY_CONFIGURATION_READINESS_INSPECTED' else 1


if __name__=='__main__':raise SystemExit(main())
