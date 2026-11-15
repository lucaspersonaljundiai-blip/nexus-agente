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
import register_single_test_contact as registration
scope=common.scope
FLAG='--owner-authorized-single-test-contact'
def main():
    con=None;actor=None;commit_attempted=False;stage='authorization_and_inputs'
    result=dict(status='NOT_ATTEMPTED',retry_allowed=False,provider_called=False,pilot_started=False)
    try:
        if sys.argv[1:]!=[FLAG] or os.environ.get('RENDER_SERVICE_ID')!=scope.SERVICE:raise PermissionError()
        fields=scope.load_binding()
        phone=os.environ.pop('PILOT_SOLO_TEST_PHONE')
        contact_key=os.environ.pop('NEXUS_META_EVENT_DIGEST_KEY').encode()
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
        con=psycopg.connect(dsn,**options)
        if con.autocommit is not False:raise PermissionError()
        with con.cursor() as cur:
            cur.execute("SELECT current_database()=%s AND current_user=%s AND session_user=current_user AND current_setting('server_version_num')::int BETWEEN 180000 AND 189999 AND (SELECT ssl FROM pg_stat_ssl WHERE pid=pg_backend_pid())",(scope.DATABASE,scope.OWNER))
            if cur.fetchone()!=(True,):raise PermissionError()
            staged=registration.stage(cur,phone=phone,key=contact_key,clinic=fields['clinic_id'])
        commit_attempted=True
        con.commit()
        with con.cursor() as cur:
            cur.execute('SET TRANSACTION READ ONLY')
            registration.verify(cur,phone=phone,key=contact_key,clinic=fields['clinic_id'],consent=staged['consent_confirmed'])
        con.rollback()
        result=dict(status='SINGLE_TEST_CONTACT_REGISTERED_VERIFIED',registered_count=1,
            consent_confirmed=staged['consent_confirmed'],provider_called=False,pilot_started=False,retry_allowed=False)
    except Exception:
        result=dict(status='STATE_UNCONFIRMED_DO_NOT_RETRY' if commit_attempted else 'REFUSED_BEFORE_COMMIT',retry_allowed=False,provider_called=False,pilot_started=False)
    finally:
        if con is not None:
            try:con.rollback();con.close()
            except Exception:result['status']='STATE_UNCONFIRMED_DO_NOT_RETRY'
    print('SOLO_TEST_CONTACT_REGISTRATION '+json.dumps(result,sort_keys=True),flush=True)
    return 0 if result['status']=='SINGLE_TEST_CONTACT_REGISTERED_VERIFIED' else 1

if __name__=='__main__':raise SystemExit(main())
