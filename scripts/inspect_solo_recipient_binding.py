"""Private read-only recipient binding check; no numbers/digests in receipts."""
import hashlib,hmac,json,os,re,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
import inspect_next_pilot_scope_plan as scope


def assessment(rows,target_digest,owner_equals_target):
    exact=len(rows)==1 and rows[0][0]=='PAI' and hmac.compare_digest(rows[0][1],target_digest)
    return dict(registered_count=len(rows),sole_patient_matches_requested_recipient=exact,
        sole_patient_consented=bool(exact and rows[0][2] is True),
        operator_number_equals_patient=owner_equals_target,
        professional_contact_registered=any(r[0]=='MEDICO' for r in rows))


def main():
    result=dict(status='SOLO_RECIPIENT_NOT_VERIFIED',read_only=True,provider_called=False,pilot_started=False)
    stage='private_inputs'
    try:
        if sys.argv[1:]!=['--inspect-solo-recipient-only'] or os.environ.get('RENDER_SERVICE_ID')!=scope.SERVICE:raise PermissionError()
        fields=scope.load_binding()
        result['input_presence']={name:bool(os.environ.get(name)) for name in ('NEXUS_SOLO_TEST_RECIPIENT','NEXUS_META_ALLOWED_TEST_SENDER','NEXUS_META_EVENT_DIGEST_KEY','PILOT_DATABASE_ADMIN_DSN')}
        target=os.environ.pop('NEXUS_SOLO_TEST_RECIPIENT')
        owner=os.environ.pop('NEXUS_META_ALLOWED_TEST_SENDER')
        key=os.environ.pop('NEXUS_META_EVENT_DIGEST_KEY').encode()
        dsn=os.environ.pop('PILOT_DATABASE_ADMIN_DSN')
        for name in list(os.environ):
            if name.startswith(('PILOT_','NEXUS_')):os.environ.pop(name,None)
        if not re.fullmatch('[0-9]{10,15}',target) or not re.fullmatch('[0-9]{10,15}',owner) or len(key)<32:raise ValueError()
        import psycopg
        from psycopg.conninfo import conninfo_to_dict
        cfg=conninfo_to_dict(dsn)
        stage='exact_database_target'
        if (cfg.get('dbname')!=scope.DATABASE or cfg.get('user')!=scope.OWNER or
            cfg.get('host') not in ('dpg-dbqggalbedkc73dhkn30-a','dpg-dbqggalbedkc73dhkn30-a.virginia-postgres.render.com') or
            set(cfg)-{'dbname','user','host','port','password','sslmode'} or cfg.get('port','5432')!='5432'):raise PermissionError()
        with psycopg.connect(dsn,sslmode='require',require_auth='scram-sha-256',connect_timeout=5,autocommit=False,
            options='-c default_transaction_read_only=on -c search_path=pg_catalog -c statement_timeout=5000 -c lock_timeout=1000') as con:
            con.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY')
            stage='readonly_identity_and_contact_binding'
            identity=con.execute("SELECT current_database()=%s AND current_user=%s AND session_user=current_user AND current_setting('transaction_read_only')='on' AND (SELECT ssl FROM pg_stat_ssl WHERE pid=pg_backend_pid())",(scope.DATABASE,scope.OWNER)).fetchone()
            if identity!=(True,):raise PermissionError()
            digest=hmac.new(key,('family_contact\0'+fields['clinic_id']+'\0'+target).encode(),hashlib.sha256).hexdigest()
            rows=con.execute('SELECT role,contact_digest,consent_confirmed FROM public.nexus_family_pilot_contacts WHERE clinic_id=%s ORDER BY role',(fields['clinic_id'],)).fetchall()
            result.update(assessment(rows,digest,hmac.compare_digest(owner,target)))
            result['status']='SOLO_RECIPIENT_BINDING_INSPECTED'
            con.rollback()
    except Exception:result['stage']=stage
    print('SOLO_RECIPIENT_BINDING '+json.dumps(result,sort_keys=True),flush=True)
    return 0 if result['status']=='SOLO_RECIPIENT_BINDING_INSPECTED' else 1


if __name__=='__main__':raise SystemExit(main())
