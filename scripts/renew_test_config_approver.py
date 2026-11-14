"""Owner-authorized renewal of expired exact-scope TEST configuration approval.

Requires a separately staged generated password in the private secret manager.
No secret output, provider call, WRITE-policy change, service content or START.
Only the existing grant expiry/revision, role expiry and UPDATE(updated_at) change.
"""
import base64
import hmac
import json
import os
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
import apply_real_test_runtime_acl as common
import test_config_approver_security as security
import renew_test_config_authority as renewal
scope=common.scope
FLAG='--owner-authorized-24hour-test-config-renewal'


def main():
    con=None;actor=None;commit_attempted=False;stage='authorization_and_inputs'
    result=dict(status='NOT_ATTEMPTED',retry_allowed=False,provider_called=False,pilot_started=False)
    try:
        if sys.argv[1:]!=[FLAG] or os.environ.get('RENDER_SERVICE_ID')!=scope.SERVICE:raise PermissionError()
        fields=scope.load_binding()
        dsn=os.environ.pop('PILOT_DATABASE_ADMIN_DSN')
        password=os.environ.pop('PILOT_CONFIG_APPROVER_PASSWORD')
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
        cipher=scope.EnvelopeCipher(Provider())
        options=dict(sslmode='require',require_auth='scram-sha-256',connect_timeout=5,autocommit=False,
            options='-c search_path=pg_catalog -c statement_timeout=10000 -c lock_timeout=1000 -c idle_in_transaction_session_timeout=15000')
        stage='locked_precommit_renewal'
        con=psycopg.connect(dsn,**options)
        relations=common.targets((scope.ROOT/scope.ACL_PATH).read_text())
        with con.cursor() as cur:
            cur.execute("SELECT current_database()=%s AND current_user=%s AND session_user=current_user AND current_setting('server_version_num')::int BETWEEN 180000 AND 189999 AND (SELECT ssl FROM pg_stat_ssl WHERE pid=pg_backend_pid())",(scope.DATABASE,scope.OWNER))
            if cur.fetchone()!=(True,):raise PermissionError()
            baseline=common.metadata(cur,relations)
            record=renewal.renew(cur,cipher=cipher,index=index,fields=fields)
            security.verify_grant(cur,cipher=cipher,record=record,head_timestamp_update=True)
            if common.metadata(cur,relations)!=baseline:raise PermissionError('Ordinary runtime ACL changed')
        stage='one_commit_attempt';commit_attempted=True;con.commit()
        stage='new_readonly_owner_verification'
        with con.cursor() as cur:
            cur.execute('SET TRANSACTION READ ONLY')
            security.verify_grant(cur,cipher=cipher,record=record,head_timestamp_update=True)
            if common.metadata(cur,relations)!=baseline:raise PermissionError('Postcommit runtime ACL drift')
        con.rollback()
        stage='dedicated_scram_login_verification'
        actor=psycopg.connect(**(cfg|options|dict(user=security.ROLE,password=password)))
        with actor.cursor() as cur:
            cur.execute('SET TRANSACTION READ ONLY')
            cur.execute("SELECT current_database()=%s AND current_user=%s AND session_user=current_user AND (SELECT ssl FROM pg_stat_ssl WHERE pid=pg_backend_pid())",(scope.DATABASE,security.ROLE))
            if cur.fetchone()!=(True,):raise PermissionError()
            cur.execute('SELECT count(*)=1 FROM nexus_service_config_admin_v1.grants')
            if cur.fetchone()!=(True,):raise PermissionError()
        actor.rollback()
        result.update(status='TEST_CONFIG_APPROVER_RENEWED_SCOPED_VERIFIED',
            role_password_preserved=True,credential_verified_via_scram=True,
            existing_scoped_config_grant_renewed=True,current_configuration_revision=record['current_configuration_revision'],expires_at=record['expiry'].isoformat(),
            maximum_lifetime_seconds=86400,connection_limit=4,
            strict_approver_acl_verified=True,ordinary_runtime_catalog_unchanged=True,
            service_content_approved=False,write_policy_changed=False)
    except Exception as error:
        result.update(status='STATE_UNCONFIRMED_DO_NOT_RETRY' if commit_attempted else 'REFUSED_BEFORE_COMMIT',
            stage=stage,error_type=type(error).__name__,sqlstate=getattr(error,'sqlstate',None))
    finally:
        for connection in (actor,con):
            if connection is not None:
                try:connection.rollback();connection.close()
                except Exception:result['status']='STATE_UNCONFIRMED_DO_NOT_RETRY'
    print('TEST_CONFIG_APPROVER_RENEWAL '+json.dumps(result,sort_keys=True),flush=True)
    return 0 if result['status']=='TEST_CONFIG_APPROVER_RENEWED_SCOPED_VERIFIED' else 1


if __name__=='__main__':raise SystemExit(main())

