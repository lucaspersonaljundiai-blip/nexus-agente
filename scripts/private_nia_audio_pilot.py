"""Private bounded upload/one-welcome test. No endpoint, STT or booking.

Do not execute without the owner's specific temporary Meta credential custody
and one audio+text test approval. Existing private FREE service only. It never
resumes a paid/suspended worker, changes Calendar, or messages another person.
"""
import base64
from datetime import datetime, timedelta, timezone
import hashlib
import io
import json
import os
from pathlib import Path
import signal
from contextlib import contextmanager
import sys
import zipfile

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'nexus_integrado'))
from nexus_adaptacao import nia_audio as audio
from nexus_adaptacao import operator_whatsapp_send as operator
from nexus_adaptacao.google_oauth_pg_storage import EnvelopeCipher

SERVICE = 'srv-dbqjc0ec6qcc73fh2mag'
RUN = 'nia-audio-owner-20261114-v1'
ARCHIVE_SHA = 'd425a60f0341145636dc5a0b4ad4b3895b78b5bfc00203d8b37bc8dfd082157f'
APPROVAL = 'NIA-30-UPLOAD-ONE-WELCOME-20M-20261114'
OPERATOR_SCHEMA = tuple(ddl.replace('CREATE TABLE IF NOT EXISTS nexus_operator_',
    'CREATE TABLE IF NOT EXISTS public.nexus_operator_') for ddl in operator._SCHEMA)
RUN_TABLE = 'public.nexus_nia_audio_private_runs_v1'
RUN_DDL = '''CREATE TABLE public.nexus_nia_audio_private_runs_v1 (
 run_id TEXT PRIMARY KEY, approval TEXT NOT NULL,
 recipient_digest TEXT NOT NULL, source_event TEXT NOT NULL,
 catalog_sha256 TEXT NOT NULL,
 opens_at TIMESTAMPTZ NOT NULL, closes_at TIMESTAMPTZ NOT NULL,
 state TEXT NOT NULL CHECK(state IN ('prepared','uploaded','text_accepted','audio_accepted')),
 provider_key TEXT, provider_nonce BYTEA, provider_ciphertext BYTEA,
 CHECK(closes_at=opens_at+interval '20 minutes')
);
REVOKE ALL ON public.nexus_nia_audio_private_runs_v1 FROM PUBLIC;
CREATE FUNCTION public.nexus_nia_audio_immutable_grant() RETURNS trigger
 LANGUAGE plpgsql SET search_path=pg_catalog AS $$ BEGIN
 IF TG_OP IN ('DELETE','TRUNCATE') THEN RAISE EXCEPTION 'Retain audio approval'; END IF;
 IF (NEW.run_id,NEW.approval,NEW.recipient_digest,NEW.source_event,NEW.catalog_sha256,NEW.opens_at,NEW.closes_at)
 IS DISTINCT FROM (OLD.run_id,OLD.approval,OLD.recipient_digest,OLD.source_event,OLD.catalog_sha256,OLD.opens_at,OLD.closes_at)
 THEN RAISE EXCEPTION 'Immutable audio approval'; END IF;
 IF NEW.state<>OLD.state AND NOT ((OLD.state='prepared' AND NEW.state='uploaded')
 OR (OLD.state='uploaded' AND NEW.state='text_accepted')
 OR (OLD.state='text_accepted' AND NEW.state='audio_accepted'))
 THEN RAISE EXCEPTION 'Audio run cannot be replayed'; END IF;
 RETURN NEW; END $$;
CREATE TRIGGER immutable_audio_approval BEFORE UPDATE OR DELETE ON public.nexus_nia_audio_private_runs_v1
 FOR EACH ROW EXECUTE FUNCTION public.nexus_nia_audio_immutable_grant();
CREATE TRIGGER retain_audio_approval BEFORE TRUNCATE ON public.nexus_nia_audio_private_runs_v1
 FOR EACH STATEMENT EXECUTE FUNCTION public.nexus_nia_audio_immutable_grant();
REVOKE ALL ON FUNCTION public.nexus_nia_audio_immutable_grant() FROM PUBLIC;
'''


@contextmanager
def bounded_private_io():
    """POSIX/private main thread only; a trickling reply cannot outlive 15s."""
    audio.require(signal.getitimer(signal.ITIMER_REAL)==(0.0,0.0))
    previous=signal.getsignal(signal.SIGALRM)
    def expired(*args):raise TimeoutError('Private provider deadline')
    signal.signal(signal.SIGALRM,expired)
    signal.setitimer(signal.ITIMER_REAL,15)
    try:yield
    finally:
        signal.setitimer(signal.ITIMER_REAL,0)
        signal.signal(signal.SIGALRM,previous)


class PrivateGraphTransport(audio.MetaAudioTransport):
    def _post(self,*args,**kwargs):
        with bounded_private_io():return super()._post(*args,**kwargs)


def report(**data):
    print('NIA_PRIVATE_AUDIO '+json.dumps(data,sort_keys=True),flush=True)


class PrivateAudioPilot:
    def __init__(self, env):
        audio.require(env.get('RENDER_SERVICE_ID') == SERVICE)
        import psycopg
        from psycopg.conninfo import make_conninfo
        dsn=env['PILOT_DATABASE_ADMIN_DSN']
        self.config=dict(clinic=env['NEXUS_META_TEST_CLINIC_ID'],phone=env['NEXUS_META_TEST_PHONE_NUMBER_ID'],
            recipient=env['NEXUS_META_ALLOWED_TEST_SENDER'],version=env['NEXUS_META_GRAPH_VERSION'],
            meta_token=env['NEXUS_META_ACCESS_TOKEN'],key=env['NEXUS_META_EVENT_DIGEST_KEY'].encode(),
            dsn=make_conninfo(dsn,sslmode='require',require_auth='scram-sha-256'),audio_enabled=True)
        c=self.config
        audio.require(c['phone']==audio.PHONE and operator._PHONE.fullmatch(c['recipient']) is not None
            and len(c['key'])>=32 and json.loads(env['NEXUS_META_CLINIC_PHONE_IDS_JSON'],object_pairs_hook=operator._pairs)=={c['clinic']:audio.PHONE})
        self.catalog=audio.approved_catalog()
        def connect():
            return psycopg.connect(c['dsn'],connect_timeout=5,autocommit=False,
                options='-c search_path=pg_catalog,public -c statement_timeout=5000 -c lock_timeout=2000 -c idle_in_transaction_session_timeout=60000')
        self.connect=connect
        self.registry=audio.MediaRegistry(connect)
        self.wire=PrivateGraphTransport(c,enabled=True)
        encryption=base64.b64decode(env['PILOT_BROWSER_ENCRYPTION_KEY_B64'],validate=True)
        audio.require(len(encryption)==32)
        class Provider:
            def active(self):return 'render-v1',encryption
            def get(self,key):
                audio.require(key=='render-v1');return encryption
        self.cipher=EnvelopeCipher(Provider())

    def target(self,cur):
        cur.execute("SELECT current_database()='nexus_whatsapp_inbox_teste',current_user='nexus_inbox_teste',session_user=current_user,(SELECT ssl FROM pg_stat_ssl WHERE pid=pg_backend_pid())")
        audio.require(cur.fetchone()==(True,True,True,True))

    def guard(self, *, state=None, permit_expired=False):
        c=self.config
        with self.connect() as con,con.cursor() as cur:
            self.target(cur)
            cur.execute('SELECT approval,recipient_digest,source_event,catalog_sha256,opens_at,closes_at,state,clock_timestamp() FROM '+RUN_TABLE+' WHERE run_id=%s FOR SHARE',(RUN,))
            row=cur.fetchone()
            audio.require(row is not None and row[0]==APPROVAL and row[1]==operator._digest(c,'operator-recipient',c['clinic'],c['recipient']) and row[3]==audio.CATALOG_SHA256)
            audio.require(row[5]-row[4]==timedelta(minutes=20))
            if not permit_expired:audio.require(row[4]<=row[7] and row[7]+timedelta(seconds=30)<row[5])
            if state is not None:audio.require(row[6]==state)
            # The grant is bound to a real committed, signed single-owner inbound.
            sender_digest=operator._digest(c,'sender',c['clinic'],c['recipient'])
            cur.execute("SELECT event_timestamp,received_at FROM public.nexus_meta_sandbox_events WHERE clinic_id=%s AND event_key=%s AND kind='message' AND sender_digest=%s",(c['clinic'],row[2],sender_digest))
            source=cur.fetchone()
            audio.require(source is not None and all(type(t) is int for t in source))
            if not permit_expired:audio.require(max(source)<=int(row[7].timestamp())+60 and min(source)>int(row[7].timestamp())-86400)
        self.source_event,self.deadline=row[2],row[5]
        return True

    def prepare(self, approval):
        audio.require(approval==APPROVAL)
        c=self.config
        with self.connect() as con,con.cursor() as cur:
            self.target(cur)
            for table in ('public.nexus_nia_audio_assets_v1',RUN_TABLE):
                cur.execute('SELECT to_regclass(%s) IS NULL',(table,))
                audio.require(cur.fetchone()==(True,))
            cur.execute('SELECT clock_timestamp()');now=cur.fetchone()[0]
            source_digest=operator._digest(c,'sender',c['clinic'],c['recipient'])
            cur.execute("SELECT event_key FROM public.nexus_meta_sandbox_events WHERE clinic_id=%s AND kind='message' AND sender_digest=%s AND event_timestamp>extract(epoch FROM clock_timestamp()-interval '24 hours') AND received_at>extract(epoch FROM clock_timestamp()-interval '24 hours') ORDER BY received_at DESC LIMIT 1",(c['clinic'],source_digest))
            source=cur.fetchone();audio.require(source is not None)
            cur.execute(audio.ASSET_SCHEMA_SQL)
            cur.execute(RUN_DDL)
            for ddl in OPERATOR_SCHEMA:cur.execute(ddl)
            cur.execute('INSERT INTO '+RUN_TABLE+' (run_id,approval,recipient_digest,source_event,catalog_sha256,opens_at,closes_at,state) '
                "VALUES(%s,%s,%s,%s,%s,%s,%s,'prepared')",(RUN,APPROVAL,
                    operator._digest(c,'operator-recipient',c['clinic'],c['recipient']),source[0],audio.CATALOG_SHA256,now,now+timedelta(minutes=20)))
        report(phase='finite_private_approval_committed',window_minutes=20,google_called=False)

    def archive(self):
        root=Path(__file__).resolve().parents[1]/'private_assets'
        encoded=b''.join((root/f'nia_30_audios_20261114.zip.b64.part{i:02d}').read_bytes().strip() for i in range(1,7))
        audio.require(len(encoded)==5095560)
        raw=base64.b64decode(encoded,validate=True)
        audio.require(hashlib.sha256(raw).hexdigest()==ARCHIVE_SHA)
        z=zipfile.ZipFile(io.BytesIO(raw))
        audio.require(len(z.namelist())==34 and len(set(z.namelist()))==34)
        return z

    def upload(self):
        self.guard(state='prepared')
        with self.archive() as z:
            for number in range(1,31):
                clip=self.catalog.clip(number)
                name='NIA_30_audios/'+clip.file
                audio.require(z.getinfo(name).file_size==clip.size)
                data=z.read(name)
                outcome=self.registry.upload_once(clip,data,self.wire,guard=lambda:self.guard(state='prepared'))
                if outcome['state'] not in ('ready','existing'):
                    report(phase='upload_stopped',clip_number=number,**outcome)
                    return False
                self.registry.lookup(clip)
                report(phase='media_ready',clip_number=number,external_attempts=outcome['external_attempts'])
        with self.connect() as con,con.cursor() as cur:
            self.target(cur)
            cur.execute('UPDATE '+RUN_TABLE+" SET state='uploaded' WHERE run_id=%s AND state='prepared' AND clock_timestamp()<closes_at RETURNING run_id",(RUN,))
            audio.require(cur.fetchone()==(RUN,))
        report(phase='all_30_media_ids_committed',messages_sent=0)
        return True

    def send_welcome(self):
        self.guard(state='uploaded')
        config=self.config
        text_doc=dict(request_id=RUN+'-text',to=config['recipient'],
            text='Teste da NIA: segue o áudio de boas-vindas que você gravou. Nenhuma consulta foi marcada.')
        with bounded_private_io():
            result=operator.send_once(config,text_doc,pre_http_check=lambda:self.guard(state='uploaded'))
        report(phase='companion_text_result',**result)
        if not result.get('provider_accepted') or result.get('result_persisted') is False or result.get('state')=='failed':return False
        with self.connect() as con,con.cursor() as cur:
            self.target(cur)
            cur.execute('UPDATE '+RUN_TABLE+" SET state='text_accepted' WHERE run_id=%s AND state='uploaded' AND clock_timestamp()<closes_at RETURNING run_id",(RUN,))
            audio.require(cur.fetchone()==(RUN,))
        clip=self.catalog.clip(1)
        media_id=self.registry.lookup(clip)
        def state_loader():
            self.guard(state='text_accepted')
            text_status=operator.status(config,RUN+'-text')
            audio.require(text_status.get('provider_accepted') is True and text_status['state']!='failed')
            return audio.AudioState(config['recipient'],clip.clip_id,self.source_event,self.deadline,
                True,True,False,True,frozenset({'new_conversation','paired_text_accepted'}))
        def retain(request_id,provider_id):
            envelope=self.cipher.seal('nia-audio-private-provider-v1',RUN.encode(),json.dumps({'request_id':request_id,'provider_id':provider_id}).encode())
            with self.connect() as con,con.cursor() as cur:
                self.target(cur)
                cur.execute('UPDATE '+RUN_TABLE+' SET provider_key=%s,provider_nonce=%s,provider_ciphertext=%s WHERE run_id=%s AND provider_key IS NULL RETURNING run_id',(*envelope,RUN))
                audio.require(cur.fetchone()==(RUN,))
        result=audio.send_recorded_audio_once(config,clip=clip,media_id=media_id,
            source_event=self.source_event,state_loader=state_loader,wire=self.wire,
            clock=lambda:datetime.now(timezone.utc),request_id=RUN+'-audio',enabled=True,
            private_receipt_sink=retain)
        report(phase='welcome_audio_result',**result)
        if result.get('provider_accepted') and result.get('result_persisted') is True:
            with self.connect() as con,con.cursor() as cur:
                self.target(cur)
                cur.execute('UPDATE '+RUN_TABLE+" SET state='audio_accepted' WHERE run_id=%s AND state='text_accepted' RETURNING run_id",(RUN,))
                audio.require(cur.fetchone()==(RUN,))
            return True
        return False

    def receipt(self):
        self.guard(permit_expired=True)
        c=self.config
        with self.connect() as con,con.cursor() as cur:
            self.target(cur)
            cur.execute('SELECT provider_key,provider_nonce,provider_ciphertext,opens_at FROM '+RUN_TABLE+' WHERE run_id=%s',(RUN,))
            row=cur.fetchone();audio.require(row is not None and row[0] is not None)
            protected=json.loads(self.cipher.open('nia-audio-private-provider-v1',RUN.encode(),row[:3]))
            provider=protected['provider_id'];audio.require(protected['request_id']==RUN+'-audio' and operator._PROVIDER.fullmatch(provider) is not None)
            cur.execute("SELECT delivery_state,event_timestamp,event_key,fingerprint FROM public.nexus_meta_sandbox_events WHERE clinic_id=%s AND kind='status' AND received_at>=%s AND event_timestamp>=%s ORDER BY received_at LIMIT 1000",(c['clinic'],int(row[3].timestamp())-60,int(row[3].timestamp())-60))
            rows=cur.fetchall()
        recipient_digest=operator._digest(c,'operator-recipient',c['clinic'],c['recipient'])
        pd=operator._digest(c,'operator-provider',c['clinic'],audio.PHONE,recipient_digest,provider)
        matches=[]
        for state,timestamp,key,fp in rows:
            if state not in ('sent','delivered','read','failed') or type(timestamp) is not int:continue
            expected_key=operator._digest(c,'key',c['clinic'],'status',provider,state,str(timestamp))
            expected_fp=operator._digest(c,'fp',c['clinic'],'status',provider,str(timestamp),state,c['recipient'])
            if key==expected_key and fp==expected_fp:matches.append((pd,state,None))
        if matches:operator._store_operator_receipts(c,recipient_digest,matches,batch=False,other_items=False)
        result=operator.status(c,RUN+'-audio')
        report(phase='correlated_signed_audio_receipt',matching_statuses=len(matches),**result)
        return result.get('delivery_confirmed') is True


def main():
    stage='arguments'
    try:
        args=sys.argv[1:]
        audio.require(args and args[0] in ('--prepare-approved','--upload','--send-welcome','--receipt'))
        if args[0]=='--prepare-approved':audio.require(args[1:]==[APPROVAL])
        else:audio.require(len(args)==1)
        stage='private_inputs'
        pilot=PrivateAudioPilot(os.environ)
        stage=args[0][2:]
        if args[0]=='--prepare-approved':pilot.prepare(args[1]);ok=True
        elif args[0]=='--upload':ok=pilot.upload()
        elif args[0]=='--send-welcome':ok=pilot.send_welcome()
        else:ok=pilot.receipt()
        return 0 if ok else 2
    except Exception:
        report(phase=stage,outcome='UNCONFIRMED_NO_AUTOMATIC_RETRY',google_called=False)
        return 2


if __name__=='__main__':raise SystemExit(main())
