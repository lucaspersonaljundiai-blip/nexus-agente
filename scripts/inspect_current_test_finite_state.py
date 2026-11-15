"""Private metadata/count-only finite-state inspection. No mutation/provider."""
import json,os,sys


def main():
    result=dict(status='NOT_INSPECTED',read_only=True,provider_called=False,pilot_started=False)
    try:
        if sys.argv[1:]!=['--inspect-current-test-finite-state-only'] or os.environ.get('RENDER_SERVICE_ID')!='srv-dbqjc0ec6qcc73fh2mag':raise PermissionError()
        dsn=os.environ.pop('PILOT_DATABASE_ADMIN_DSN')
        for key in list(os.environ):
            if key.startswith(('NEXUS_','PILOT_')):os.environ.pop(key,None)
        import psycopg
        from psycopg.conninfo import conninfo_to_dict
        cfg=conninfo_to_dict(dsn)
        if (cfg.get('dbname')!='nexus_whatsapp_inbox_teste' or cfg.get('user')!='nexus_inbox_teste'
            or cfg.get('host') not in ('dpg-dbqggalbedkc73dhkn30-a','dpg-dbqggalbedkc73dhkn30-a.virginia-postgres.render.com')
            or cfg.get('port','5432')!='5432' or set(cfg)-{'host','port','dbname','user','password','sslmode'}):raise PermissionError()
        with psycopg.connect(dsn,sslmode='require',require_auth='scram-sha-256',connect_timeout=5,autocommit=False,
            options='-c default_transaction_read_only=on -c search_path=pg_catalog -c statement_timeout=5000 -c lock_timeout=1000') as con:
            con.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ,READ ONLY')
            if con.execute("SELECT current_database()='nexus_whatsapp_inbox_teste' AND current_user='nexus_inbox_teste' AND session_user=current_user AND current_setting('transaction_read_only')='on' AND (SELECT ssl FROM pg_stat_ssl WHERE pid=pg_backend_pid())").fetchone()!=(True,):raise PermissionError()
            result['constraints']=con.execute("SELECT conrelid::regclass::text,conname,pg_get_constraintdef(oid) FROM pg_catalog.pg_constraint WHERE conrelid IN ('public.nexus_family_pilot_window'::regclass,'public.nexus_family_pilot_window_history'::regclass,'nexus_pilot_refresh_v1.private_approvals'::regclass) AND contype='c' ORDER BY 1,2").fetchall()
            result['private_approval_count']=con.execute('SELECT count(*) FROM nexus_pilot_refresh_v1.private_approvals').fetchone()[0]
            result['operation_count']=con.execute('SELECT count(*) FROM nexus_pilot_refresh_v1.operations').fetchone()[0]
            result['fence_states']=con.execute('SELECT state,count(*) FROM nexus_pilot_refresh_v1.fences GROUP BY state ORDER BY state').fetchall()
            result['windows']=con.execute("SELECT duration_seconds,closes_at<=clock_timestamp(),active_run_id IS NOT NULL,EXISTS(SELECT 1 FROM public.nexus_family_pilot_window_history h WHERE h.clinic_id=w.clinic_id AND h.run_id=w.active_run_id AND (h.opens_at,h.closes_at,h.duration_seconds)=(w.opens_at,w.closes_at,w.duration_seconds)) FROM public.nexus_family_pilot_window w WHERE clinic_id='nexus-piloto'").fetchall()
            result['read_policy_positive_infinity_count']=con.execute("SELECT count(*) FROM nexus_calendar_policy_v1.policies WHERE valid_until='infinity'::timestamptz").fetchone()[0]
            result['pair_states']=con.execute('SELECT lane,state FROM nexus_current_test_pair_refresh_v1.attempts ORDER BY lane').fetchall()
            # Fixed aggregate-only postflight. No message bodies, identities,
            # media references, tokens or decrypted envelopes leave the DB.
            summaries={}
            for table,group in (
                ('public.nexus_family_pilot_sessions','stage'),
                ('public.nexus_family_pilot_bookings',None),
                ('public.trinity_test_booking_claim','state'),
                ('public.nexus_family_calendar_writes','state'),
                ('morpheus_changes_v1.operations','state'),
                ('morpheus_changes_v1.bookings',None),
                ('public.nexus_nia_audio_assets_v1','state'),
                ('public.nexus_family_audio_preferences_v1',None)):
                if con.execute('SELECT to_regclass(%s) IS NOT NULL',(table,)).fetchone()!=(True,):
                    summaries[table]={'present':False}
                elif group is None:
                    summaries[table]={'present':True,'count':con.execute('SELECT count(*) FROM '+table).fetchone()[0]}
                else:
                    summaries[table]={'present':True,'states':con.execute('SELECT '+group+',count(*) FROM '+table+' GROUP BY '+group+' ORDER BY '+group).fetchall()}
            result['postflight']=summaries
            con.rollback();result['status']='CURRENT_TEST_FINITE_STATE_INSPECTED'
    except Exception:pass
    print('CURRENT_TEST_FINITE_STATE '+json.dumps(result,sort_keys=True),flush=True)
    return 0 if result['status']=='CURRENT_TEST_FINITE_STATE_INSPECTED' else 1


if __name__=='__main__':raise SystemExit(main())
