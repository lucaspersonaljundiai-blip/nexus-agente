"""Finite owner-authorized WRITE-policy renewal and encrypted test scope.

Explicit read-only inspection is separate from mutation. No provider or START.
"""
import base64
import hmac
import json
import os
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
import apply_real_test_runtime_acl as common
import run_test_write_scope_once as runner
scope=common.scope
FLAG='--owner-authorized-twohour-test-write-scope'
DAY_FLAG='--owner-authorized-24hour-test-write-scope'
RECONCILE='--owner-authorized-24hour-test-write-reconciliation'
INSPECT='--inspect-test-write-scope-only'


def main():
    con=None;actor=None;commit_attempted=False;stage='authorization_and_inputs'
    result=dict(status='NOT_ATTEMPTED',retry_allowed=False,provider_called=False,pilot_started=False)
    try:
        if sys.argv[1:] not in ([FLAG],[DAY_FLAG],[RECONCILE],[INSPECT]) or os.environ.get('RENDER_SERVICE_ID')!=scope.SERVICE:raise PermissionError()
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
        cipher=scope.EnvelopeCipher(Provider())
        options=dict(sslmode='require',require_auth='scram-sha-256',connect_timeout=5,autocommit=False,
            options='-c search_path=pg_catalog -c statement_timeout=10000 -c lock_timeout=1000 -c idle_in_transaction_session_timeout=15000')
        stage='private_target_validation'
        con=psycopg.connect(dsn,**options)
        with con.cursor() as cur:
            cur.execute("SELECT current_database()=%s AND current_user=%s AND session_user=current_user AND current_setting('server_version_num')::int BETWEEN 180000 AND 189999 AND (SELECT ssl FROM pg_stat_ssl WHERE pid=pg_backend_pid())",(scope.DATABASE,scope.OWNER))
            if cur.fetchone()!=(True,):raise PermissionError()
        con.rollback()
        if sys.argv[1:]==[INSPECT]:
            with con.cursor() as cur:
                cur.execute('SET TRANSACTION READ ONLY')
                data=runner.authenticated_inputs(cur,cipher=cipher,index=index,fields=fields,lock=False)
                content=data['approved'].content
                result=dict(status='AUTHENTICATED_WRITE_SCOPE_INPUTS_INSPECTED',read_only=True,
                    configuration_effective_from=content.effective_from.isoformat(),
                    configuration_valid_until=content.valid_until.isoformat(),
                    configuration_current=content.effective_from<=data['now']<content.valid_until,
                    session_has_15min_margin=(data['session_expires_at']-data['now']).total_seconds()>900,
                    write_policy_current=data['policy'].valid_until>data['now'],
                    retry_allowed=False,provider_called=False,pilot_started=False)
                cur.execute('SELECT role,count(*),count(*) FILTER (WHERE consent_confirmed IS TRUE) FROM public.nexus_family_pilot_contacts WHERE clinic_id=%s GROUP BY role ORDER BY role',(fields['clinic_id'],))
                roles={}
                for role,total,consented in cur.fetchall():
                    if role not in ('MEDICO','PAI','ESPOSA','MAE','IRMA'):raise PermissionError('Unexpected test roster role')
                    roles[role]=dict(total=total,consented=consented)
                result['test_participant_roles']=roles
            con.rollback()
        else:result=runner.execute_once(con,cipher=cipher,index=index,fields=fields,
            authorization_profile='twenty-four-hour-v1' if sys.argv[1:] in ([DAY_FLAG],[RECONCILE]) else 'two-hour-v1',
            reconcile_existing=sys.argv[1:]==[RECONCILE])
    except Exception:
        result=dict(status='REFUSED_BEFORE_COMMIT',retry_allowed=False,provider_called=False,pilot_started=False)
    finally:
        if con is not None:
            try:con.rollback();con.close()
            except Exception:result['status']='STATE_UNCONFIRMED_DO_NOT_RETRY'
    print('TEST_WRITE_SCOPE_RENEWAL '+json.dumps(result,sort_keys=True),flush=True)
    return 0 if result['status'] in ('WRITE_SCOPE_RECONCILED_POSTCOMMIT_VERIFIED','WRITE_SCOPE_RENEWED_POSTCOMMIT_VERIFIED','AUTHENTICATED_WRITE_SCOPE_INPUTS_INSPECTED') else 1


if __name__=='__main__':raise SystemExit(main())

