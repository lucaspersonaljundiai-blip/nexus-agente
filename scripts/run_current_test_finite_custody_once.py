"""Private Render boundary for one owner-authorized five-minute TEST custody.

Runs only in the existing inert private TEST build. No provider request,
token refresh, public endpoint, START, scheduler, retry or restart support.
"""
import argparse,base64,hmac,json,os,time
from datetime import datetime
from current_test_finite_custody import CurrentTestCustody,common


def main():
    result=dict(status='REFUSED_BEFORE_COMMIT',provider_called=False,pilot_started=False,retry_allowed=False)
    job=None;stage='private_inputs'
    try:
        parser=argparse.ArgumentParser()
        mode=parser.add_mutually_exclusive_group(required=True)
        mode.add_argument('--owner-authorized-current-test-five-minute-custody-once',action='store_true')
        mode.add_argument('--owner-authorized-close-expired-unused-custody-once',action='store_true')
        mode.add_argument('--owner-authorized-next-current-test-five-minute-custody-once',action='store_true')
        mode.add_argument('--owner-authorized-third-current-test-five-minute-custody-once',action='store_true')
        mode.add_argument('--owner-authorized-close-expired-third-custody-once',action='store_true')
        mode.add_argument('--owner-authorized-fourth-current-test-ten-minute-custody-once',action='store_true')
        mode.add_argument('--owner-authorized-close-expired-fourth-custody-once',action='store_true')
        mode.add_argument('--owner-authorized-fifth-current-test-ten-minute-custody-once',action='store_true')
        parser.add_argument('--run-id',required=True);parser.add_argument('--opens-at');parser.add_argument('--deployment-ref',required=True)
        parser.add_argument('--previous-opens-at');parser.add_argument('--previous-closes-at');parser.add_argument('--previous-deployment-ref')
        args=parser.parse_args()
        chain=((common.scope.RUN_ID,'01483e531afabaee2310095420ec5abf948a4046'),('nia-pilot-20261115-v2','aca14663573cef2c492990face71443c871af051'))
        expected_run=('nia-pilot-20261115-v4' if args.owner_authorized_fourth_current_test_ten_minute_custody_once else 'nia-pilot-20261115-v3' if args.owner_authorized_third_current_test_five_minute_custody_once or args.owner_authorized_close_expired_third_custody_once else 'nia-pilot-20261115-v2' if args.owner_authorized_next_current_test_five_minute_custody_once or (args.owner_authorized_close_expired_unused_custody_once and args.run_id==chain[1][0]) else common.scope.RUN_ID)
        if args.owner_authorized_fifth_current_test_ten_minute_custody_once:expected_run='nia-pilot-20261115-v5'
        if args.owner_authorized_close_expired_fourth_custody_once:expected_run='nia-pilot-20261115-v4'
        if os.environ.get('RENDER_SERVICE_ID')!=common.scope.SERVICE or args.run_id!=expected_run:raise PermissionError()
        fields=common.scope.load_binding()
        target=os.environ.pop('NEXUS_SOLO_TEST_RECIPIENT');digest=os.environ.pop('NEXUS_META_EVENT_DIGEST_KEY').encode()
        dsn=os.environ.pop('PILOT_DATABASE_ADMIN_DSN')
        key=base64.b64decode(os.environ.pop('PILOT_BROWSER_ENCRYPTION_KEY_B64'),validate=True)
        index=base64.b64decode(os.environ.pop('PILOT_BROWSER_INDEX_KEY_B64'),validate=True)
        for name in list(os.environ):
            if name.startswith(('NEXUS_','PILOT_')):os.environ.pop(name,None)
        if len(key)!=32 or len(index)!=32 or hmac.compare_digest(key,index):raise PermissionError()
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
            options='-c search_path=pg_catalog,public -c lock_timeout=1000 -c statement_timeout=5000 -c idle_in_transaction_session_timeout=15000')
        stage='exact_private_database'
        with connect() as con:
            row=con.execute("SELECT current_database()=%s AND current_user=%s AND session_user=current_user AND current_setting('server_version_num')::int BETWEEN 180000 AND 189999 AND (SELECT ssl FROM pg_stat_ssl WHERE pid=pg_backend_pid())",(common.scope.DATABASE,common.scope.OWNER)).fetchone()
            if row!=(True,):raise PermissionError()
        options=dict(connect=connect,cipher=common.scope.EnvelopeCipher(Provider()),index=index,fields=fields,target=target,digest_key=digest,run_id=args.run_id,deployment_ref=args.deployment_ref)
        if args.owner_authorized_fifth_current_test_ten_minute_custody_once:
            from current_test_finite_custody import FifthTenMinuteCustody
            chain=chain+(('nia-pilot-20261115-v3','bf8b3359e17bd523cae7f0ce901239e1d1d829d8'),('nia-pilot-20261115-v4','18cb0f63b9fba82b1bb2becedcab872131df81de'))
            job=FifthTenMinuteCustody(previous_run_id=chain[-1][0],previous_deployment_ref=chain[-1][1],retained_runs=chain,**options)
        elif args.owner_authorized_close_expired_fourth_custody_once:
            from current_test_finite_custody import FourthExpiredTenMinuteCustody
            chain=chain+(('nia-pilot-20261115-v3','bf8b3359e17bd523cae7f0ce901239e1d1d829d8'),('nia-pilot-20261115-v4','18cb0f63b9fba82b1bb2becedcab872131df81de'))
            job=FourthExpiredTenMinuteCustody(**options)
        elif args.owner_authorized_fourth_current_test_ten_minute_custody_once:
            from current_test_finite_custody import FourthTenMinuteCustody
            chain=chain+(('nia-pilot-20261115-v3','bf8b3359e17bd523cae7f0ce901239e1d1d829d8'),)
            job=FourthTenMinuteCustody(previous_run_id=chain[-1][0],previous_deployment_ref=chain[-1][1],retained_runs=chain,**options)
        elif args.owner_authorized_third_current_test_five_minute_custody_once:
            from current_test_finite_custody import NextCurrentTestCustody
            job=NextCurrentTestCustody(previous_run_id=chain[-1][0],previous_deployment_ref=chain[-1][1],retained_runs=chain,**options)
        elif args.owner_authorized_next_current_test_five_minute_custody_once:
            from current_test_finite_custody import NextCurrentTestCustody
            job=NextCurrentTestCustody(previous_run_id=common.scope.RUN_ID,previous_deployment_ref='01483e531afabaee2310095420ec5abf948a4046',**options)
        else:job=CurrentTestCustody(**options)
        if args.owner_authorized_close_expired_unused_custody_once or args.owner_authorized_close_expired_third_custody_once or args.owner_authorized_close_expired_fourth_custody_once:
            if args.owner_authorized_close_expired_third_custody_once:
                chain=chain+(('nia-pilot-20261115-v3','bf8b3359e17bd523cae7f0ce901239e1d1d829d8'),)
            retained=chain if args.run_id==chain[-1][0] else None
            expected_ref=chain[-1][1] if retained else chain[0][1]
            if args.opens_at is not None or args.previous_deployment_ref!=expected_ref:raise PermissionError()
            result=job.close_expired_unused_once(expected_opens_at=datetime.fromisoformat(args.previous_opens_at),expected_closes_at=datetime.fromisoformat(args.previous_closes_at),expected_deployment_ref=args.previous_deployment_ref,retained_runs=retained)
            print('CURRENT_TEST_EXPIRED_UNUSED_RECONCILIATION '+json.dumps(result,sort_keys=True),flush=True)
            return 0
        if args.opens_at is None or any((args.previous_opens_at,args.previous_closes_at,args.previous_deployment_ref)):raise PermissionError()
        stage='authenticated_finite_run_preparation'
        result=job.prepare_once(opens_at=datetime.fromisoformat(args.opens_at))
        print('CURRENT_TEST_FINITE_CUSTODY '+json.dumps(result,sort_keys=True),flush=True)
        stage='finite_heartbeat'
        started=time.monotonic();first=True
        while time.monotonic()-started<(21 if job.duration_seconds==600 else 16)*60:
            with connect() as con:now=con.execute('SELECT clock_timestamp()').fetchone()[0]
            if now>=job.closes:break
            deadline=job.heartbeat()
            if first:
                print('CURRENT_TEST_CUSTODY_READY '+json.dumps(dict(run_id=job.run_id,ready_until=deadline.isoformat(),provider_called=False,pilot_started=False)),flush=True)
                first=False
            time.sleep(10)
        else:raise PermissionError('Finite process limit')
        result.update(status='CURRENT_TEST_CUSTODY_EXPIRED_NO_RESTART')
    except Exception:
        result=dict(status='STATE_UNCONFIRMED_DO_NOT_RETRY' if job is not None and job.commit_attempted else 'REFUSED_BEFORE_COMMIT',stage=job.stage if job is not None else stage,provider_called=False,pilot_started=False,retry_allowed=False)
    print('CURRENT_TEST_FINITE_CUSTODY '+json.dumps(result,sort_keys=True),flush=True)
    return 0 if result['status']=='CURRENT_TEST_CUSTODY_EXPIRED_NO_RESTART' else 1


if __name__=='__main__':raise SystemExit(main())
