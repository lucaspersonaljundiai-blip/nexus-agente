"""Exact private TEST boundary for the single pre-run credential pair refresh."""
import argparse,base64,hmac,json,os
from current_test_pair_refresh import CurrentTestPairRefresh,common,CLIENT


def main():
    result=dict(status='INPUTS_REFUSED',provider_calls=0,pilot_started=False,retry_allowed=False)
    try:
        parser=argparse.ArgumentParser()
        mode=parser.add_mutually_exclusive_group(required=True)
        mode.add_argument('--owner-authorized-current-test-pair-refresh-once',action='store_true')
        mode.add_argument('--owner-authorized-second-current-test-pair-refresh-once',action='store_true')
        mode.add_argument('--owner-authorized-third-current-test-pair-refresh-once',action='store_true')
        mode.add_argument('--owner-authorized-fourth-current-test-pair-refresh-once',action='store_true')
        parser.add_argument('--run-id',required=True);parser.add_argument('--deployment-ref',required=True)
        args=parser.parse_args()
        if os.environ.get('RENDER_SERVICE_ID')!=common.scope.SERVICE:raise PermissionError()
        fields=common.scope.load_binding()
        if os.environ.pop('NEXUS_GOOGLE_CLIENT_ID')!=CLIENT:raise PermissionError()
        secret=os.environ.pop('NEXUS_GOOGLE_CLIENT_SECRET')
        target=os.environ.pop('NEXUS_SOLO_TEST_RECIPIENT');digest=os.environ.pop('NEXUS_META_EVENT_DIGEST_KEY').encode()
        dsn=os.environ.pop('PILOT_DATABASE_ADMIN_DSN')
        key=base64.b64decode(os.environ.pop('PILOT_BROWSER_ENCRYPTION_KEY_B64'),validate=True)
        index=base64.b64decode(os.environ.pop('PILOT_BROWSER_INDEX_KEY_B64'),validate=True)
        for name in list(os.environ):
            if name.startswith(('NEXUS_','PILOT_')):os.environ.pop(name,None)
        if len(key)!=32 or len(index)!=32 or hmac.compare_digest(key,index) or not 1<=len(secret)<=4096:raise PermissionError()
        class Provider:
            def active(self):return 'render-v1',key
            def get(self,name):
                if name!='render-v1':raise PermissionError()
                return key
        import psycopg
        from psycopg.conninfo import conninfo_to_dict
        cfg=conninfo_to_dict(dsn)
        if (cfg.get('dbname')!=common.scope.DATABASE or cfg.get('user')!=common.scope.OWNER
            or cfg.get('host') not in ('dpg-dbqggalbedkc73dhkn30-a','dpg-dbqggalbedkc73dhkn30-a.virginia-postgres.render.com')
            or cfg.get('port','5432')!='5432' or set(cfg)-{'host','port','dbname','user','password','sslmode'}):raise PermissionError()
        def connect():return psycopg.connect(dsn,sslmode='require',require_auth='scram-sha-256',connect_timeout=5,autocommit=False,
            options='-c search_path=pg_catalog,public -c lock_timeout=1000 -c statement_timeout=5000 -c idle_in_transaction_session_timeout=20000')
        with connect() as con:
            row=con.execute("SELECT current_database()=%s AND current_user=%s AND session_user=current_user AND current_setting('server_version_num')::int BETWEEN 180000 AND 189999 AND (SELECT ssl FROM pg_stat_ssl WHERE pid=pg_backend_pid())",(common.scope.DATABASE,common.scope.OWNER)).fetchone()
            if row!=(True,):raise PermissionError()
        extra={}
        if args.owner_authorized_second_current_test_pair_refresh_once:
            if args.run_id!='nia-pair-20261115-r2':raise PermissionError()
            extra=dict(journal_round=2,retained_runs=((common.scope.RUN_ID,'01483e531afabaee2310095420ec5abf948a4046'),('nia-pilot-20261115-v2','aca14663573cef2c492990face71443c871af051')))
        if args.owner_authorized_third_current_test_pair_refresh_once:
            if args.run_id!='nia-pair-20261115-r3':raise PermissionError()
            from prepare_current_test_media_once import CHAIN
            extra=dict(journal_round=3,retained_runs=CHAIN)
        if args.owner_authorized_fourth_current_test_pair_refresh_once:
            if args.run_id!='nia-pair-20261115-r4':raise PermissionError()
            from prepare_current_test_media_once import CHAIN
            extra=dict(journal_round=4,retained_runs=CHAIN+(('nia-pilot-20261115-v4','18cb0f63b9fba82b1bb2becedcab872131df81de'),))
        job=CurrentTestPairRefresh(**extra,connect=connect,cipher=common.scope.EnvelopeCipher(Provider()),index=index,fields=fields,target=target,digest_key=digest,run_id=args.run_id,deployment_ref=args.deployment_ref)
        result=job.execute_once(secret)
    except Exception:pass
    print('CURRENT_TEST_PAIR_REFRESH '+json.dumps(result,sort_keys=True),flush=True)
    return 0 if result['status']=='CURRENT_TEST_PAIR_REFRESHED_VERIFIED' else 1


if __name__=='__main__':raise SystemExit(main())
