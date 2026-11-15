"""Explicit private current-TEST boundary for one expired WRITE token refresh."""
import base64,hmac,json,os,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
import apply_real_test_runtime_acl as common
from refresh_existing_test_write import ExistingTestWriteRefresh,CLIENT
scope=common.scope
FLAG='--owner-authorized-existing-test-write-refresh-once'


def main():
    result=dict(status='REFUSED_BEFORE_CLAIM',provider_called=False,pilot_started=False,retry_allowed=False)
    try:
        if sys.argv[1:]!=[FLAG] or os.environ.get('RENDER_SERVICE_ID')!=scope.SERVICE:raise PermissionError()
        fields=scope.load_binding()
        if os.environ.pop('NEXUS_GOOGLE_CLIENT_ID')!=CLIENT:raise PermissionError()
        secret=os.environ.pop('NEXUS_GOOGLE_CLIENT_SECRET')
        if type(secret) is not str or not 1<=len(secret)<=4096:raise ValueError()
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
        def connect():return psycopg.connect(dsn,sslmode='require',require_auth='scram-sha-256',connect_timeout=5,autocommit=False,
            options='-c search_path=pg_catalog,public -c statement_timeout=5000 -c lock_timeout=1000 -c idle_in_transaction_session_timeout=20000')
        with connect() as con:
            con.execute('SET TRANSACTION READ ONLY')
            row=con.execute("SELECT current_database()=%s AND current_user=%s AND session_user=current_user AND current_setting('server_version_num')::int BETWEEN 180000 AND 189999 AND (SELECT ssl FROM pg_stat_ssl WHERE pid=pg_backend_pid())",(scope.DATABASE,scope.OWNER)).fetchone()
            if row!=(True,):raise PermissionError()
        job=ExistingTestWriteRefresh(connect=connect,cipher=scope.EnvelopeCipher(Provider()),index=index,fields=fields)
        result=job.execute(secret)
    except Exception:pass
    print('CURRENT_TEST_WRITE_REFRESH '+json.dumps(result,sort_keys=True),flush=True)
    return 0 if result['status']=='EXISTING_TEST_WRITE_REFRESHED_VERIFIED' else 1


if __name__=='__main__':raise SystemExit(main())
