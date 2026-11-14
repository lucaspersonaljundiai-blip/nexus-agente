"""Finite one-owner presentation/intake rehearsal, separate from family roles.

Only fixed fictional choices are retained. No clinical text, phone, raw message,
media ID, enrollment, Calendar call, diagnosis or booking confirmation.
The private administrator issues a real finite run; ingress cannot issue one.
"""
from datetime import timedelta
import hashlib
import hmac
import json

from . import nia_home_menu as home
from . import operator_whatsapp_send as operator
from .family_pilot_pg import _parse
from .family_recorded_audio import source_timestamp

RUNS = 'public.nexus_owner_navigation_runs_v1'
EVENTS = 'public.nexus_owner_navigation_events_v1'
REFS = 'public.nexus_owner_navigation_refs_v1'
MAX_EVENTS = 24
APPROVAL = 'NIA-OWNER-NAVIGATION-20M-20261114'
RUN = 'nia-owner-navigation-20261114-v1'
DDL = '''CREATE TABLE public.nexus_owner_navigation_runs_v1 (
 run_id TEXT PRIMARY KEY, approval TEXT NOT NULL, clinic_id TEXT NOT NULL,
 recipient_digest TEXT NOT NULL, source_event TEXT NOT NULL,
 opens_at TIMESTAMPTZ NOT NULL, closes_at TIMESTAMPTZ NOT NULL,
 enabled BOOLEAN NOT NULL DEFAULT TRUE,
 phase TEXT NOT NULL CHECK(phase IN ('home','reason','visit','exams','collected','stopped')),
 version INTEGER NOT NULL DEFAULT 0 CHECK(version BETWEEN 0 AND 24),
 reason INTEGER CHECK(reason BETWEEN 1 AND 3),
 visit INTEGER CHECK(visit BETWEEN 1 AND 2),
 exams INTEGER CHECK(exams BETWEEN 1 AND 3),
 audio_enabled BOOLEAN NOT NULL DEFAULT TRUE,
 CHECK(closes_at=opens_at+interval '20 minutes')
);
CREATE TABLE public.nexus_owner_navigation_events_v1 (
 run_id TEXT NOT NULL REFERENCES public.nexus_owner_navigation_runs_v1(run_id),
 event_key TEXT NOT NULL CHECK(event_key ~ '^[0-9a-f]{64}$'),
 fingerprint TEXT NOT NULL CHECK(fingerprint ~ '^[0-9a-f]{64}$'),
 sequence INTEGER NOT NULL CHECK(sequence BETWEEN 0 AND 24),
 expected_phase TEXT NOT NULL,
 source_timestamp BIGINT NOT NULL,
 reply_kind TEXT NOT NULL CHECK(reply_kind IN ('home','text')),
 reply_text TEXT NOT NULL CHECK(length(reply_text) BETWEEN 1 AND 1024),
 clip_number INTEGER CHECK(clip_number IN (1,3,4,28)),
 state TEXT NOT NULL CHECK(state IN ('queued','attempted','accepted','unknown','canceled')),
 PRIMARY KEY(run_id,event_key), UNIQUE(run_id,sequence)
);
CREATE TABLE public.nexus_owner_navigation_refs_v1 (
 run_id TEXT NOT NULL, event_key TEXT NOT NULL, channel TEXT NOT NULL CHECK(channel IN ('text','audio','image')),
 key_id TEXT NOT NULL, nonce BYTEA NOT NULL, ciphertext BYTEA NOT NULL,
 PRIMARY KEY(run_id,event_key,channel),
 FOREIGN KEY(run_id,event_key) REFERENCES public.nexus_owner_navigation_events_v1(run_id,event_key)
);
REVOKE ALL ON public.nexus_owner_navigation_runs_v1,public.nexus_owner_navigation_events_v1,
 public.nexus_owner_navigation_refs_v1 FROM PUBLIC;
CREATE FUNCTION public.nexus_owner_navigation_guard_v1() RETURNS trigger
 LANGUAGE plpgsql SET search_path=pg_catalog AS $$ BEGIN
 IF TG_OP IN ('DELETE','TRUNCATE') THEN RAISE EXCEPTION 'Retain owner rehearsal'; END IF;
 IF (NEW.run_id,NEW.approval,NEW.clinic_id,NEW.recipient_digest,NEW.source_event,NEW.opens_at,NEW.closes_at)
 IS DISTINCT FROM (OLD.run_id,OLD.approval,OLD.clinic_id,OLD.recipient_digest,OLD.source_event,OLD.opens_at,OLD.closes_at)
 OR (NOT OLD.enabled AND NEW.enabled) OR NEW.version<OLD.version
 THEN RAISE EXCEPTION 'Immutable owner rehearsal scope'; END IF;
 RETURN NEW; END $$;
CREATE TRIGGER owner_navigation_scope BEFORE UPDATE OR DELETE ON public.nexus_owner_navigation_runs_v1
 FOR EACH ROW EXECUTE FUNCTION public.nexus_owner_navigation_guard_v1();
CREATE TRIGGER owner_navigation_retain BEFORE TRUNCATE ON public.nexus_owner_navigation_runs_v1
 FOR EACH STATEMENT EXECUTE FUNCTION public.nexus_owner_navigation_guard_v1();
REVOKE ALL ON FUNCTION public.nexus_owner_navigation_guard_v1() FROM PUBLIC;
'''

REASON = 'Ensaio com dados fictícios: qual é o motivo? Responda 1 para avaliação, 2 para limpeza ou 3 para revisão.'
VISIT = 'Essa será a primeira consulta (1) ou um retorno (2)? Use apenas a opção numérica neste ensaio.'
EXAMS = 'Vai apresentar exames fictícios? Responda 1 para sim, 2 para não ou 3 para não sei.'
UNSUPPORTED_AUDIO = 'A interpretação dos áudios ainda não está disponível neste ensaio. Responda por texto ou pelas opções do menu.'
PREF_TEXT = 'Vamos continuar só por texto neste ensaio. Para voltar a receber áudio e texto, envie AUDIO E TEXTO.'
PREF_AUDIO = 'Vamos continuar com áudio e texto neste ensaio. Para receber somente texto, envie SO TEXTO.'


class Unavailable(PermissionError):
    pass


class Busy(Unavailable):
    pass


def require(value):
    if value is not True:
        raise Unavailable('Owner rehearsal unavailable')


def digest(key,*parts):
    return hmac.new(key,'\0'.join(parts).encode(),hashlib.sha256).hexdigest()


def parse(raw, *, owner, phone):
    """Original-byte HMAC/clinic verification is mandatory before this parser."""
    try:
        event = _parse(raw,phone_id=phone)
    except ValueError:
        data=json.loads(raw,object_pairs_hook=operator._pairs)
        require(len(data['entry'])==1 and len(data['entry'][0]['changes'])==1)
        value=data['entry'][0]['changes'][0]['value']
        messages=value.get('messages')
        require(type(messages) is list and len(messages)==1 and not value.get('statuses'))
        msg=messages[0]
        require(msg.get('type')=='audio' and value['metadata']['phone_number_id']==phone)
        require(type(msg.get('id')) is str and operator._PROVIDER.fullmatch(msg['id']) is not None)
        event=dict(kind='message',sender=msg.get('from'),provider_id=msg['id'],
            body='OWNER_AUDIO_UNSUPPORTED',input_kind='audio')
    require(type(event.get('sender')) is str and hmac.compare_digest(event['sender'],owner))
    timestamp=source_timestamp(raw) if event['kind']=='message' else None
    if event['kind']=='message':require(type(timestamp) is int)
    return dict(event,timestamp=timestamp)


def intake_summary(reason,visit,exams):
    require(reason in (1,2,3) and visit in (1,2) and exams in (1,2,3))
    return ('Dados fictícios registrados: '+{1:'avaliação fictícia',2:'limpeza fictícia',3:'revisão fictícia'}[reason]+', '+
        ('primeira consulta' if visit==1 else 'retorno')+', exames: '+{1:'sim',2:'não',3:'não sei'}[exams]+'. '+
        'Nenhuma consulta foi confirmada. O agendamento integrado com aprovação do profissional ainda precisa ser validado.')


def transition(current, event):
    """Fixed enums only; this state machine never creates an appointment."""
    phase,reason,visit,exams,enabled=current
    body,kind=event['body'],event['input_kind']
    next_state=[phase,reason,visit,exams,enabled]
    reply_kind='text';clip=None
    if kind=='audio':return next_state,'text',UNSUPPORTED_AUDIO,None
    if kind=='text' and body in ('SO TEXTO','SÓ TEXTO'):
        next_state[4]=False;return next_state,'text',PREF_TEXT,None
    if kind=='text' and body in ('AUDIO E TEXTO','ÁUDIO E TEXTO'):
        next_state[4]=True;return next_state,'text',PREF_AUDIO,28
    action=home.action_for(body,kind)
    if kind=='text' and body in ('MENU','NEXUS PILOTO'):
        return next_state,'home',home.CURRENT_MENU if phase in ('home','collected') else home.PENDING,None
    if action=='informacoes':return next_state,'home',home.INFORMATION,None
    if action in ('remarcar','cancelar'):return next_state,'home',home.BOOKING_REQUIRED,None
    if action=='agendar' and phase in ('home','collected'):
        return ['reason',None,None,None,enabled],'text',REASON,None
    if kind=='text' and phase=='reason' and body in ('1','2','3'):
        next_state[0]='visit';next_state[1]=int(body);return next_state,'text',VISIT,3
    if kind=='text' and phase=='visit' and body in ('1','2'):
        next_state[0]='exams';next_state[2]=int(body);return next_state,'text',EXAMS,4
    if kind=='text' and phase=='exams' and body in ('1','2','3'):
        next_state[0]='collected';next_state[3]=int(body)
        summary=intake_summary(reason,visit,int(body))
        return next_state,'text',summary,None
    text={'reason':REASON,'visit':VISIT,'exams':EXAMS}.get(phase,home.CURRENT_MENU)
    return next_state,'text' if phase not in ('home','collected') else 'home',text,None


class OwnerNavigationStore:
    def __init__(self,connect,*,clinic,owner,key,run_id=RUN):
        require(callable(connect) and type(key) is bytes and len(key)>=32)
        require(type(clinic) is str and bool(clinic) and type(owner) is str
            and operator._PHONE.fullmatch(owner) is not None and run_id==RUN)
        self.connect=connect;self.clinic=clinic;self.owner=owner;self.key=key;self.run=run_id

    def scope(self,cur, *, lock='FOR SHARE', allow_closed=False):
        require(lock in ('FOR SHARE','FOR UPDATE'))
        cur.execute("SELECT current_database()='nexus_whatsapp_inbox_teste',session_user=current_user,"
            '(SELECT ssl FROM pg_stat_ssl WHERE pid=pg_backend_pid())')
        require(cur.fetchone()==(True,True,True))
        cur.execute('SELECT approval,clinic_id,recipient_digest,source_event,opens_at,closes_at,enabled,'
            'phase,version,reason,visit,exams,audio_enabled,clock_timestamp() FROM '+RUNS+
            ' WHERE run_id=%s '+lock,(self.run,))
        row=cur.fetchone()
        require(row is not None and row[:3]==(APPROVAL,self.clinic,digest(self.key,'owner-recipient',self.clinic,self.owner)))
        require(row[5]-row[4]==timedelta(minutes=20))
        if not allow_closed:require(row[6] is True and row[4]<=row[13] and row[13]+timedelta(seconds=30)<row[5])
        return row

    def ingest(self,raw,event):
        require(event['kind']=='message' and event['sender']==self.owner)
        key=digest(self.key,'owner-event',self.clinic,event['provider_id'])
        fp=hmac.new(self.key,raw,hashlib.sha256).hexdigest()
        stop=event['input_kind']=='text' and event['body'] in ('PARAR','STOP')
        with self.connect() as con,con.cursor() as cur:
            row=self.scope(cur,lock='FOR UPDATE',allow_closed=stop)
            require(row[4].timestamp()-60<=event['timestamp']<=row[13].timestamp()+60)
            require(row[13].timestamp()-event['timestamp']<86400)
            cur.execute('SELECT fingerprint FROM '+EVENTS+' WHERE run_id=%s AND event_key=%s',(self.run,key))
            prior=cur.fetchone()
            if prior is not None:
                require(prior==(fp,));return {'new':False,'stopped':not row[6]}
            if stop:
                if not row[6]:return {'new':False,'stopped':True}
                cur.execute("UPDATE "+RUNS+" SET enabled=FALSE,phase='stopped' WHERE run_id=%s",(self.run,))
                cur.execute("UPDATE "+EVENTS+" SET state='canceled' WHERE run_id=%s AND state='queued'",(self.run,))
                return {'new':True,'stopped':True}
            require(row[8]<MAX_EVENTS)
            cur.execute("SELECT 1 FROM "+EVENTS+" WHERE run_id=%s AND state IN ('queued','attempted','unknown') LIMIT 1",(self.run,))
            if cur.fetchone() is not None:raise Busy('Owner response pending')
            state,kind,text,clip=transition((row[7],row[9],row[10],row[11],row[12]),event)
            sequence=row[8]+1
            cur.execute('UPDATE '+RUNS+' SET phase=%s,reason=%s,visit=%s,exams=%s,audio_enabled=%s,version=%s WHERE run_id=%s',
                (*state[:4],state[4],sequence,self.run))
            cur.execute('INSERT INTO '+EVENTS+' (run_id,event_key,fingerprint,sequence,expected_phase,source_timestamp,'
                "reply_kind,reply_text,clip_number,state) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,'queued')",
                (self.run,key,fp,sequence,state[0],event['timestamp'],kind,text,clip))
        return {'new':True,'stopped':False}
