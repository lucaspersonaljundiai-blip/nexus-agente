"""Read-only build preflight; no webhook, consent mutation, sends or Calendar."""
import sys,os,json
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'nexus_integrado'))
from datetime import datetime,timezone
from nexus_adaptacao import family_consent_only as consent
from nexus_adaptacao.test_inbound_public_wsgi import _INBOX_SETTINGS, runtime_environment

def main():
    con=None;result=dict(status='SOLO_CONSENT_NOT_READY',read_only=True,provider_called=False,pilot_started=False)
    stage='service_and_environment'
    try:
        if os.environ.get('RENDER_SERVICE_ID')!='srv-dbqgbnmi0phs73cjgfp0':raise PermissionError()
        if any(k.startswith('NEXUS_') and k not in _INBOX_SETTINGS for k in os.environ):raise PermissionError()
        env=runtime_environment(os.environ)
        stage='consent_configuration'
        consent.configuration(env,datetime.now(timezone.utc))
        if env.get('NEXUS_FAMILY_CONSENT_PROFILE')!='solo-current-v1':raise PermissionError()
        from psycopg.conninfo import conninfo_to_dict
        from nexus_adaptacao.google_service_scram_pg import connect_service
        stage='database_target'
        dsn=env['NEXUS_META_POSTGRES_DSN'];cfg=conninfo_to_dict(dsn)
        result['target_checks']=dict(host=cfg.get('host')=='dpg-dbqggalbedkc73dhkn30-a',database=cfg.get('dbname')=='nexus_whatsapp_inbox_teste',runtime_role=cfg.get('user')=='nexus_pilot_runtime_v1',allowed_fields=not bool(set(cfg)-{'host','dbname','user','password','port','sslmode','require_auth'}))
        if (cfg.get('host')!='dpg-dbqggalbedkc73dhkn30-a' or cfg.get('dbname')!='nexus_whatsapp_inbox_teste' or cfg.get('user')!='nexus_pilot_runtime_v1' or set(cfg)-{'host','dbname','user','password','port','sslmode','require_auth'} or cfg.get('port','5432')!='5432'):raise PermissionError()
        stage='readonly_database_connection'
        con=connect_service(dsn,sslmode='require',connect_timeout=5,autocommit=False,options='-c default_transaction_read_only=on -c statement_timeout=5000 -c lock_timeout=1000')
        with con.cursor() as cur:
            cur.execute("SELECT current_database()='nexus_whatsapp_inbox_teste' AND current_user='nexus_pilot_runtime_v1' AND session_user=current_user AND current_setting('transaction_read_only')='on' AND (SELECT ssl FROM pg_stat_ssl WHERE pid=pg_backend_pid())")
            if cur.fetchone()!=(True,):raise PermissionError()
            stage='single_participant'
            cur.execute('SELECT role,consent_confirmed FROM public.nexus_family_pilot_contacts WHERE clinic_id=%s',(consent.CLINIC,))
            rows=cur.fetchall()
            if len(rows)!=1 or rows[0][0]!='PAI' or type(rows[0][1]) is not bool:raise PermissionError()
        con.rollback();result.update(status='SOLO_CONSENT_READONLY_PREFLIGHT_PASSED',registered_count=1,consent_confirmed=rows[0][1])
    except Exception as error:result.update(stage=stage,error_type=type(error).__name__)
    finally:
        if con is not None:
            try:con.rollback();con.close()
            except Exception:result['status']='SOLO_CONSENT_NOT_READY'
    print('SOLO_CONSENT_INBOUND '+json.dumps(result,sort_keys=True),flush=True)
    return 0 if result['status']=='SOLO_CONSENT_READONLY_PREFLIGHT_PASSED' else 1
if __name__=='__main__':raise SystemExit(main())
