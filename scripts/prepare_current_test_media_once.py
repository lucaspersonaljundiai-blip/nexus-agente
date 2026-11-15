"""Exact private TEST media preparation. No START, Calendar or message send."""
import base64,hashlib,hmac,json,os,re,sys
from pathlib import Path
from current_test_finite_custody import NextCurrentTestCustody,common
from nexus_adaptacao import nia_audio as audio
from nexus_adaptacao import nia_welcome_image as image
from nexus_adaptacao import family_recorded_audio as recorded
from nexus_adaptacao import operator_whatsapp_send as operator

CHAIN=((common.scope.RUN_ID,'01483e531afabaee2310095420ec5abf948a4046'),
    ('nia-pilot-20261115-v2','aca14663573cef2c492990face71443c871af051'),
    ('nia-pilot-20261115-v3','bf8b3359e17bd523cae7f0ce901239e1d1d829d8'))
ROLE='nexus_pilot_runtime_v1'
TABLES=(recorded.PREFERENCE_TABLE,'public.nexus_nia_audio_assets_v1',image.TABLE,
    'public.nexus_operator_whatsapp_attempts','public.nexus_operator_whatsapp_receipts')


def policies(contact,recipient):
    if not all(type(v) is str and audio._SHA.fullmatch(v) is not None for v in (contact,recipient)):raise PermissionError()
    return {recorded.PREFERENCE_TABLE:"(clinic_id='nexus-piloto' AND contact_digest='"+contact+"')",
        'public.nexus_nia_audio_assets_v1':"(phone_id='"+audio.PHONE+"')",
        image.TABLE:"(phone_id='"+audio.PHONE+"')",
        'public.nexus_operator_whatsapp_attempts':"(clinic_id='nexus-piloto' AND recipient_digest='"+recipient+"')",
        'public.nexus_operator_whatsapp_receipts':"(clinic_id='nexus-piloto' AND recipient_digest='"+recipient+"')"}


def prepare_schema(cur,*,contact,recipient):
    """Caller already holds the exact closed-custody/authority locks."""
    from psycopg import sql
    expected=policies(contact,recipient)
    cur.execute('SELECT to_regclass(%s) IS NULL,to_regclass(%s) IS NULL',
        (recorded.PREFERENCE_TABLE,image.TABLE))
    if cur.fetchone()!=(True,True):raise PermissionError('Existing media preparation must be inspected, never replayed')
    for table in TABLES:
        if table in (recorded.PREFERENCE_TABLE,image.TABLE):continue
        cur.execute('SELECT relowner=current_user::regrole,relrowsecurity,NOT EXISTS(SELECT 1 FROM pg_policy WHERE polrelid=c.oid) FROM pg_class c WHERE oid=%s::regclass',(table,))
        if cur.fetchone()!=(True,False,True):raise PermissionError('Unexpected existing media ACL/RLS')
    cur.execute(recorded.SCHEMA_SQL);cur.execute(image.SCHEMA_SQL)
    grants={recorded.PREFERENCE_TABLE:dict(SELECT=('clinic_id','contact_digest','audio_enabled','last_event_digest','last_seen_at','channel_closes_at'),INSERT=('clinic_id','contact_digest','audio_enabled','last_event_digest','last_seen_at','channel_closes_at'),UPDATE=('audio_enabled','last_event_digest','last_seen_at','channel_closes_at')),
        'public.nexus_nia_audio_assets_v1':dict(SELECT=('phone_id','clip_id','asset_sha256','asset_size','state','media_id','updated_at')),
        image.TABLE:dict(SELECT=('phone_id','clip_id','asset_sha256','asset_size','state','media_id','updated_at')),
        'public.nexus_operator_whatsapp_attempts':dict(SELECT=('clinic_id','request_id','recipient_digest','payload_digest','claimed_at','state','provider_digest','error_code'),INSERT=('clinic_id','request_id','recipient_digest','payload_digest','claimed_at','state'),UPDATE=('state','provider_digest','error_code')),
        'public.nexus_operator_whatsapp_receipts':dict(SELECT=('clinic_id','provider_digest','recipient_digest','provider_state','observed_at','error_code'),INSERT=('clinic_id','provider_digest','recipient_digest','provider_state','observed_at','error_code'))}
    for table,expression in expected.items():
        ident=sql.Identifier(*table.split('.'))
        cur.execute(sql.SQL('ALTER TABLE {} ENABLE ROW LEVEL SECURITY').format(ident))
        cur.execute(sql.SQL('CREATE POLICY nia_solo_media ON {} FOR ALL TO {} USING ('+expression+') WITH CHECK ('+expression+')').format(ident,sql.Identifier(ROLE)))
        for privilege,columns in grants[table].items():
            cur.execute(sql.SQL('GRANT '+privilege+' ({}) ON {} TO {}').format(sql.SQL(',').join(map(sql.Identifier,columns)),ident,sql.Identifier(ROLE)))
    verify_schema(cur,contact=contact,recipient=recipient)


def verify_schema(cur,*,contact,recipient):
    for table,expression in policies(contact,recipient).items():
        cur.execute("SELECT c.relowner=current_user::regrole,c.relrowsecurity,p.polname,p.polcmd,p.polpermissive,p.polroles=ARRAY[(SELECT oid FROM pg_roles WHERE rolname=%s)],pg_get_expr(p.polqual,p.polrelid)=pg_get_expr(p.polwithcheck,p.polrelid),NOT has_table_privilege(%s,c.oid,'DELETE,TRUNCATE,REFERENCES,TRIGGER') FROM pg_class c JOIN pg_policy p ON p.polrelid=c.oid WHERE c.oid=%s::regclass",(ROLE,ROLE,table))
        if cur.fetchall()!=[(True,True,'nia_solo_media','*',True,True,True,True)]:raise PermissionError('Unexpected media policy or grants')
        cur.execute('SELECT pg_get_expr(polqual,polrelid) FROM pg_policy WHERE polrelid=%s::regclass AND polname=%s',(table,'nia_solo_media'))
        if table==recorded.PREFERENCE_TABLE:
            expected="((clinic_id = 'nexus-piloto'::text) AND (contact_digest = '"+contact+"'::text))"
        elif 'operator_whatsapp' in table:
            expected="((clinic_id = 'nexus-piloto'::text) AND (recipient_digest = '"+recipient+"'::text))"
        else:expected="(phone_id = '"+audio.PHONE+"'::text)"
        if cur.fetchone()!=(expected,):raise PermissionError('Exact media binding predicate changed')



def main():
    result=dict(status='REFUSED',provider_called=False,pilot_started=False,retry_allowed=False)
    stage='arguments'
    try:
        # Modes are explicit flags historically; keep their exact spelling.
        argv=list(sys.argv[1:])
        if not argv or argv[0] not in ('--prepare-solo-media-once','--upload-approved-welcome-image-once','--inspect-solo-media-readiness'):raise PermissionError()
        mode=argv.pop(0)
        if len(argv)!=2 or argv[0]!='--deployment-ref' or re.fullmatch('[0-9a-f]{40}',argv[1]) is None:raise PermissionError()
        deployment_ref=argv[1];env=dict(os.environ);stage='service_identity'
        if env.get('RENDER_GIT_COMMIT') not in (None,'',deployment_ref):raise PermissionError('Deployment reference differs')
        result['input_presence']={k:bool(env.get(k)) for k in ('NEXUS_META_ACCESS_TOKEN','NEXUS_META_GRAPH_VERSION')}
        if env.get('RENDER_SERVICE_ID')!=common.scope.SERVICE:raise PermissionError()
        stage='pinned_binding';fields=common.scope.load_binding();target=env['NEXUS_SOLO_TEST_RECIPIENT']
        stage='existing_meta_recipient_route'
        result['binding_checks']=dict(clinic=fields['clinic_id']=='nexus-piloto',recipient=target==env.get('NEXUS_META_ALLOWED_TEST_SENDER'),phone=env.get('NEXUS_META_TEST_PHONE_NUMBER_ID')==audio.PHONE,routes=json.loads(env['NEXUS_META_CLINIC_PHONE_IDS_JSON'],object_pairs_hook=operator._pairs)=={fields['clinic_id']:audio.PHONE})
        if (fields['clinic_id']!='nexus-piloto' or target!=env['NEXUS_META_ALLOWED_TEST_SENDER']
            or env.get('NEXUS_META_TEST_PHONE_NUMBER_ID')!=audio.PHONE
            or json.loads(env['NEXUS_META_CLINIC_PHONE_IDS_JSON'],object_pairs_hook=operator._pairs)!={fields['clinic_id']:audio.PHONE}):raise PermissionError()
        stage='private_keys';digest=env['NEXUS_META_EVENT_DIGEST_KEY'].encode();dsn=env['PILOT_DATABASE_ADMIN_DSN']
        key=base64.b64decode(env['PILOT_BROWSER_ENCRYPTION_KEY_B64'],validate=True)
        index=base64.b64decode(env['PILOT_BROWSER_INDEX_KEY_B64'],validate=True)
        if len(key)!=32 or len(index)!=32 or hmac.compare_digest(key,index):raise PermissionError()
        import psycopg
        from psycopg.conninfo import conninfo_to_dict
        stage='private_dsn_identity';cfg=conninfo_to_dict(dsn)
        if (cfg.get('dbname')!=common.scope.DATABASE or cfg.get('user')!=common.scope.OWNER
            or cfg.get('host') not in ('dpg-dbqggalbedkc73dhkn30-a','dpg-dbqggalbedkc73dhkn30-a.virginia-postgres.render.com')
            or cfg.get('port','5432')!='5432' or set(cfg)-{'host','port','dbname','user','password','sslmode'}):raise PermissionError()
        def connect():return psycopg.connect(dsn,sslmode='require',require_auth='scram-sha-256',connect_timeout=5,autocommit=False,
            options='-c search_path=pg_catalog,public -c lock_timeout=1000 -c statement_timeout=5000')
        class Provider:
            def active(self):return 'render-v1',key
            def get(self,name):
                if name!='render-v1':raise PermissionError()
                return key
        stage='retained_custody_inputs'
        job=NextCurrentTestCustody(connect=connect,cipher=common.scope.EnvelopeCipher(Provider()),index=index,fields=fields,target=target,digest_key=digest,
            run_id='nia-media-20261115-v1',deployment_ref=deployment_ref,previous_run_id=CHAIN[-1][0],previous_deployment_ref=CHAIN[-1][1],retained_runs=CHAIN)
        config=dict(clinic=fields['clinic_id'],phone=audio.PHONE,recipient=target,key=digest,
            meta_token=env.get('NEXUS_META_ACCESS_TOKEN',''),version=env.get('NEXUS_META_GRAPH_VERSION',''))
        recipient=operator._digest(config,'operator-recipient',fields['clinic_id'],target)
        def guard(cur):
            nonlocal stage
            stage='private_connected_identity';job._identity(cur)
            stage='three_closed_predecessors';job._quiet_preparation(cur)
            stage='test_database_tls'
            cur.execute("SELECT current_database()=%s AND current_setting('server_version_num')::int BETWEEN 180000 AND 189999 AND (SELECT ssl FROM pg_stat_ssl WHERE pid=pg_backend_pid())",(common.scope.DATABASE,))
            if cur.fetchone()!=(True,):raise PermissionError()
            stage='sole_consented_participant'
            cur.execute('SELECT role,contact_digest,consent_confirmed FROM public.nexus_family_pilot_contacts WHERE clinic_id=%s FOR SHARE',(fields['clinic_id'],))
            if cur.fetchall()!=[('PAI',job.target_digest,True)]:raise PermissionError()
            cur.execute("SELECT clip_id,asset_sha256,asset_size,state,media_id,updated_at>clock_timestamp()-interval '24 hours' FROM public.nexus_nia_audio_assets_v1 WHERE phone_id=%s ORDER BY clip_id",(audio.PHONE,))
            stage='thirty_pinned_audio_assets';rows=cur.fetchall();catalog=audio.approved_catalog()
            expected=sorted((catalog.clip(n).clip_id,catalog.clip(n).sha256,catalog.clip(n).size,'ready') for n in range(1,31))
            if (sorted(r[:4] for r in rows)!=expected or any(type(r[4]) is not str or audio._MEDIA.fullmatch(r[4]) is None or r[5] is not True for r in rows)):raise PermissionError('Thirty exact fresh audio assets required')
        with connect() as con,con.cursor() as cur:
            cur.execute('LOCK TABLE nexus_pilot_refresh_v1.fences,nexus_pilot_refresh_v1.operations,nexus_pilot_refresh_v1.private_approvals,public.nexus_family_pilot_window,public.nexus_family_pilot_window_history IN SHARE MODE NOWAIT')
            guard(cur)
            if mode=='--inspect-solo-media-readiness':
                con.rollback()
                print('NIA_SOLO_MEDIA '+json.dumps(dict(result,status='SOLO_MEDIA_READINESS_INSPECTED',stage=stage,read_only=True)),flush=True)
                return 0
            if mode=='--prepare-solo-media-once':
                stage='media_schema_prepare'
                result['status']='STATE_UNCONFIRMED_DO_NOT_RETRY'
                prepare_schema(cur,contact=job.target_digest,recipient=recipient)
            else:verify_schema(cur,contact=job.target_digest,recipient=recipient)
        with connect() as con,con.cursor() as cur:
            guard(cur);verify_schema(cur,contact=job.target_digest,recipient=recipient)
        if mode=='--prepare-solo-media-once':result['status']='SOLO_MEDIA_SCHEMA_PREPARED_VERIFIED'
        else:
            raw=base64.b64decode(b''.join((Path(__file__).resolve().parents[1]/'private_assets'/f'nia_welcome_image_20261114.b64.part{i:02d}').read_bytes().strip() for i in range(1,33)),validate=True)
            def upload_guard():
                with connect() as con,con.cursor() as cur:guard(cur);verify_schema(cur,contact=job.target_digest,recipient=recipient)
                return True
            result.update(status='STATE_UNCONFIRMED_DO_NOT_RETRY',provider_called=None)
            outcome=image.ImageRegistry(connect).upload_once(raw,image.MetaImageTransport(config,enabled=True),guard=upload_guard)
            result.update(status='WELCOME_IMAGE_'+outcome['state'].upper(),provider_called=outcome['external_attempts']>0)
    except Exception as error:
        result.update(stage=stage,error_type=type(error).__name__)
    print('NIA_SOLO_MEDIA '+json.dumps(result,sort_keys=True),flush=True)
    return 0 if result['status'] in ('SOLO_MEDIA_SCHEMA_PREPARED_VERIFIED','WELCOME_IMAGE_READY','WELCOME_IMAGE_EXISTING') else 1


if __name__=='__main__':raise SystemExit(main())
