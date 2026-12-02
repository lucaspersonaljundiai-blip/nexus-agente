"""Authenticated, image-bearing change messages, isolated from CREATE tokens."""
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import timedelta
import hmac
import hashlib
import json
import re
import unicodedata
from zoneinfo import ZoneInfo

from .v8_booking_changes import canonical, digest, instant, iso
from .v8_session_image import validate_presentation
from .v8_session_protocol import inspect_incoming as _session_inspect, sender_digest

_TOKEN=re.compile(r'NXS8C\.[0-9a-f]{64}\Z')
_HASH=re.compile(r'[0-9a-f]{64}\Z')
_PROVIDER=re.compile(r'wamid\.[A-Za-z0-9._:+/=-]{1,490}\Z')
_REF=re.compile(r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,199}\Z')
_FIELDS=('change_id','session_id','clinic_id','origin_sha256','booking_id','booking_revision',
    'event_id','expected_etag','request_sha256','target_sha256','message_key','phase',
    'role','recipient_digest','action','choice','expires_at')
_ROLES={'PATIENT':frozenset(('SELECT','CONFIRM','ABORT')),
    'PROFESSIONAL_TEST':frozenset(('APPROVE','REJECT'))}
_KINDS={'offer':'OFFERED','cancel_review':'CANCEL_REVIEW','patient_review':'PATIENT_REVIEW',
    'professional_review':'PROFESSIONAL_REVIEW','applied':'APPLIED','status':None}


@dataclass(frozen=True)
class PreparedChangeMessage:
    operation: dict = field(repr=False)
    kind: str
    recipient: str = field(repr=False)
    phone_id: str = field(repr=False)
    payload: dict = field(repr=False)
    actions: tuple = field(repr=False)
    presentation: dict = field(repr=False)
    message_key: str
    expires_at: object
    plan_sha256: str

    def as_dict(self):
        return dict(kind=self.kind,payload=deepcopy(self.payload),actions=deepcopy(list(self.actions)),
            presentation=deepcopy(self.presentation),message_key=self.message_key,
            expires_at=iso(self.expires_at),plan_sha256=self.plan_sha256)


_NEGATION=frozenset(('nao','nunca','jamais','sem','ninguem'))
_CANCEL_VERBS=('cancel','desmarc','desist')
_RESCHEDULE_VERBS=('remarc','reagend','reprogram')
_CHANGE_VERBS=frozenset(('mudar','trocar','alterar','adiar','antecipar','passar','transferir','mudanca','troca'))
_APPOINTMENT_NOUNS=frozenset(('horario','consulta','data','dia','agendamento','atendimento','marcacao','hora'))
_CANNOT_ATTEND=(('nao','vou','poder'),('nao','posso','ir'),('nao','vou','ir'),('nao','consigo','ir'),
    ('nao','consigo','comparecer'),('nao','poderei','ir'),('nao','poderei','comparecer'),('nao','vou','conseguir'))
_STATUS_WORDS=frozenset(('status','situacao'))
_STATUS_PHRASES=(('minha','consulta'),('quando','e'),('que','horas'),('qual','horario'),('qual','a','data'))


def _words(text):
    flat=unicodedata.normalize('NFKD',unicodedata.normalize('NFC',text)).casefold()
    flat=''.join(ch for ch in flat if not unicodedata.combining(ch))
    return re.findall(r'[a-z0-9]+',flat)


def _has(words,phrase):
    size=len(phrase)
    return any(tuple(words[i:i+size])==phrase for i in range(len(words)-size+1))


def classify_text(text):
    """Free text only opens a review (cancel/reschedule/status); it never authorizes a write.

    Returns REQUEST_CANCEL, REQUEST_RESCHEDULE, QUERY or None. Negated or
    ambiguous wording ("nao quero cancelar", "cancelar ou remarcar") is None.
    """
    if type(text) is not str or not 0<len(text.strip())<=300:return None
    words=_words(text)
    if not words or len(words)>40:return None
    def negated(index):
        return any(word in _NEGATION for word in words[max(0,index-3):index])
    cancel=any(w.startswith(_CANCEL_VERBS) and not negated(i) for i,w in enumerate(words))
    cancel=cancel or any(_has(words,phrase) for phrase in _CANNOT_ATTEND)
    reschedule=any(w.startswith(_RESCHEDULE_VERBS) and not negated(i) for i,w in enumerate(words))
    if not reschedule and any(w in _CHANGE_VERBS and not negated(i) for i,w in enumerate(words)):
        reschedule=any(w in _APPOINTMENT_NOUNS for w in words)
    reschedule=reschedule or _has(words,('outro','horario')) or _has(words,('outro','dia'))
    if cancel and reschedule:return None
    if cancel:return 'REQUEST_CANCEL'
    if reschedule:return 'REQUEST_RESCHEDULE'
    if any(w in _STATUS_WORDS for w in words) or any(_has(words,phrase) for phrase in _STATUS_PHRASES):return 'QUERY'
    return None


def inspect_incoming(raw,signature,*,app_secret,digest_key,clinic_id,phone_id,sender,now):
    """Old tokens remain IGNORED; requests open review, never authorize writes."""
    try:
        base=_session_inspect(raw,signature,app_secret=app_secret,digest_key=digest_key,
            clinic_id=clinic_id,phone_id=phone_id,sender=sender,now=now)
        if base['kind']=='STATUS':return base
        base.update(kind='IGNORED',token=None)
        body=json.loads(bytes(raw))['entry'][0]['changes'][0]['value']['messages'][0]
        if body.get('type')=='text':
            base['kind']=classify_text(body['text']['body']) or base['kind']
        elif body.get('type')=='interactive':
            interaction=body['interactive']; reply=interaction.get('type')
            token=interaction.get(reply,{}).get('id') if reply in ('button_reply','list_reply') else None
            if type(token) is str and _TOKEN.fullmatch(token):base.update(kind='ACTION',token=token)
        return base
    except Exception:
        raise PermissionError('V8 change event unavailable') from None


parse_intent=inspect_incoming


def _action_fields(value):
    if type(value) is not dict or not set(_FIELDS)<=set(value):
        raise ValueError('Complete persisted change action required')
    fields={key:value[key] for key in _FIELDS}
    for key in ('change_id','session_id','clinic_id','message_key','booking_id'):
        if type(fields[key]) is not str or not _REF.fullmatch(fields[key]):raise ValueError('Scope required')
    for key in ('origin_sha256','request_sha256','target_sha256','recipient_digest'):
        if type(fields[key]) is not str or not _HASH.fullmatch(fields[key]):raise ValueError('Digest required')
    if (type(fields['booking_revision']) is not int or fields['booking_revision']<0
            or fields['role'] not in _ROLES or fields['action'] not in _ROLES[fields['role']]
            or type(fields['choice']) is not str or len(fields['choice'])>200
            or type(fields['event_id']) is not str or not 1<=len(fields['event_id'])<=1024
            or type(fields['expected_etag']) is not str or not 1<=len(fields['expected_etag'])<=512
            or any(c in fields['expected_etag'] for c in '\r\n\0')
            or fields['phase'] not in ('CANCEL_REVIEW','OFFERED','PATIENT_REVIEW','PROFESSIONAL_REVIEW')):
        raise ValueError('Bound change action required')
    fields['expires_at']=iso(fields['expires_at'])
    return fields


def action_token(action,*,digest_key):
    if type(digest_key) is not bytes or not 32<=len(digest_key)<=8192:raise ValueError('Private key required')
    return 'NXS8C.'+hmac.new(digest_key,canonical(dict(domain='nexus-v8-booking-change-v1',
        **_action_fields(action))),hashlib.sha256).hexdigest()


def _validated(operation):
    if type(operation) is not dict or not {'intent','state','phase','revision'}<=set(operation):
        raise ValueError('Persisted change required')
    intent=operation['intent']; state=operation['state']
    if (type(intent) is not dict or type(state) is not dict
            or intent.get('request_sha256')!=digest({k:v for k,v in intent.items() if k!='request_sha256'})
            or type(operation['revision']) is not int or operation['revision']<0
            or not instant(intent['opened_at'])<instant(intent['expires_at'])
            or instant(intent['expires_at'])-instant(intent['opened_at'])>timedelta(hours=1)):
        raise ValueError('Exact episode required')
    return intent,state


def _when(start):
    return instant(start).astimezone(ZoneInfo('America/Sao_Paulo')).strftime('%d/%m/%Y às %H:%M')


def build_message(operation,kind,digest_key,recipient,*,presentation):
    """Every logical message carries the approved image; no text fallback."""
    try:
        intent,state=_validated(operation); phase=operation['phase']
        if kind not in _KINDS or (_KINDS[kind] is not None and phase!=_KINDS[kind]):raise ValueError()
        descriptor=validate_presentation(presentation)
        if descriptor!=presentation:raise ValueError()
        role='PROFESSIONAL_TEST' if kind=='professional_review' else 'PATIENT'
        expected=intent['professional_sender'] if role=='PROFESSIONAL_TEST' else intent['patient_sender']
        if recipient!=expected or (role=='PROFESSIONAL_TEST'
                and intent['professional_sender']==intent['patient_sender']
                and intent['self_review_approved'] is not True):
            raise ValueError()
        old=_when(intent['old_starts_at']); choices=intent['options']; selected=None
        if state['selected_slot'] is not None:
            selected=next((x for x in choices if x['slot_id']==state['selected_slot']),None)
            if selected is None:raise ValueError()
        specs=[]
        if kind=='offer':
            if intent['kind']!='RESCHEDULE' or not 1<=len(choices)<=3:raise ValueError()
            body='Sua consulta está marcada para '+old+'.\nEscolha o novo horário (Brasília):\n'
            body+='\n'.join(str(i+1)+'. '+_when(x['start']) for i,x in enumerate(choices))
            body+='\nA remarcação será concluída após sua confirmação e a aprovação do profissional.'
            specs=[('SELECT',x['slot_id'],instant(x['start']).astimezone(ZoneInfo('America/Sao_Paulo')).strftime('%d/%m %H:%M'),x) for x in choices]
        elif kind=='cancel_review':
            if intent['kind']!='CANCEL':raise ValueError()
            body='Você quer cancelar sua consulta de '+old+' (Brasília). Confirma o cancelamento?'
            specs=[('CONFIRM','','Cancelar consulta',None),('ABORT','','Manter consulta',None)]
        elif kind=='patient_review':
            if selected is None:raise ValueError()
            body='Remarcar de '+old+' para '+_when(selected['start'])+' (Brasília). Confirma sua escolha?'
            specs=[('CONFIRM',selected['slot_id'],'Confirmar',selected),('ABORT','','Manter consulta',None)]
        elif kind=='professional_review':
            if selected is None:raise ValueError()
            body='Aprovação do profissional — teste solo.\nRemarcar de '+old+' para '+_when(selected['start'])+' (Brasília).'
            specs=[('APPROVE',selected['slot_id'],'Aprovar remarcação',selected),('REJECT','','Não aprovar',None)]
        elif kind=='applied':
            body=('Sua consulta de '+old+' foi cancelada.' if intent['kind']=='CANCEL'
                else 'Sua consulta foi remarcada para '+_when(selected['start'])+' (Brasília).')
        else:
            bodies={'READY':'Sua solicitação está sendo verificada.',
                'ATTEMPTED':'Estou conferindo o resultado da alteração da sua consulta.',
                'UNKNOWN':'O resultado da alteração precisa de conferência. Aguarde a confirmação.',
                'REJECTED':'A alteração não foi aprovada. Esta solicitação foi encerrada.',
                'CONFLICT':'A alteração não foi concluída porque o agendamento ou o horário mudou.',
                'EXPIRED':'O prazo desta solicitação terminou. Envie cancelar ou remarcar para abrir outra.',
                'ABORTED':'A solicitação foi encerrada.'}
            if phase not in bodies:raise ValueError()
            body=bodies[phase]
        semantic=dict(request_sha256=intent['request_sha256'],phase=phase,kind=kind,
            selected=selected,confirmation=state['confirmation_event_digest'] if role=='PROFESSIONAL_TEST' else None)
        key='change:'+digest(semantic)
        actions=[];buttons=[]
        for action,choice,title,target in specs:
            fields={name:intent[name] for name in ('change_id','session_id','clinic_id','origin_sha256',
                'booking_id','booking_revision','event_id','expected_etag','request_sha256','expires_at')}
            fields.update(target_sha256=digest(target),message_key=key,phase=phase,role=role,
                recipient_digest=sender_digest(digest_key=digest_key,clinic_id=intent['clinic_id'],sender=recipient),
                action=action,choice=choice)
            fields['token']=action_token(fields,digest_key=digest_key)
            actions.append(fields);buttons.append({'type':'reply','reply':{'id':fields['token'],'title':title}})
        if not 1<=len(body)<=1024:raise ValueError()
        payload=dict(messaging_product='whatsapp',recipient_type='individual',to=recipient)
        if buttons:
            payload.update(type='interactive',interactive={'type':'button',
                'header':{'type':'image','image':{'id':descriptor['media_id']}},
                'body':{'text':body},'action':{'buttons':buttons}})
        else:payload.update(type='image',image={'id':descriptor['media_id'],'caption':body})
        # Final notices use the fresh recipient window, never action authority.
        last=instant(state['professional_last_user_at' if role=='PROFESSIONAL_TEST' else 'patient_last_user_at'])
        expiry=min(instant(descriptor['expires_at']),last+timedelta(hours=24),
            instant(intent['expires_at']) if actions else last+timedelta(hours=24))
        seal=digest(dict(operation=operation,kind=kind,recipient=recipient,payload=payload,
            actions=actions,presentation=descriptor,message_key=key,expires_at=iso(expiry)))
        return PreparedChangeMessage(deepcopy(operation),kind,recipient,intent['phone_id'],payload,
            tuple(actions),descriptor,key,expiry,seal)
    except Exception:
        raise PermissionError('V8 change message unavailable') from None


def validate_change_message(message,*,recipient,phone_id,digest_key):
    if type(message) is not PreparedChangeMessage or message.recipient!=recipient or message.phone_id!=phone_id:
        raise PermissionError('Exact prepared change message required')
    expected=build_message(message.operation,message.kind,digest_key,recipient,presentation=message.presentation)
    if message!=expected:raise PermissionError('Canonical change message required')
    return deepcopy(expected.payload)


def verify_action(event,action,*,digest_key,now,prompt_id,prompt_sent_at):
    try:
        fields=_action_fields(action);now=instant(now);sent=instant(prompt_sent_at)
        if (event.get('kind')!='ACTION' or not _PROVIDER.fullmatch(prompt_id)
                or not _PROVIDER.fullmatch(event['provider_event_id'])
                or not _HASH.fullmatch(event['event_digest'])
                or event.get('context_id') is not None and event['context_id']!=prompt_id
                or event['sender_digest']!=fields['recipient_digest']
                or not sent<=now<instant(fields['expires_at'])
                or not sent-timedelta(seconds=5)<=instant(event['timestamp'])<instant(fields['expires_at'])
                or instant(event['timestamp'])>now+timedelta(seconds=30)
                or now-instant(event['timestamp'])>=timedelta(hours=24)):
            raise ValueError()
        token=action_token(fields,digest_key=digest_key)
        if not hmac.compare_digest(event['token'],token) or not hmac.compare_digest(action['token'],token):raise ValueError()
        return {**fields,'event_digest':event['event_digest'],'timestamp':event['timestamp'],
            'provider_event_id':event['provider_event_id']}
    except Exception:raise PermissionError('V8 change action unavailable') from None


def _kind(phase):
    return {'CANCEL_REVIEW':'cancel_review','OFFERED':'offer','PATIENT_REVIEW':'patient_review',
        'PROFESSIONAL_REVIEW':'professional_review'}[phase]


def verify_reply(operation,messages,raw,signature,*,app_secret,digest_key,now):
    intent,state=_validated(operation);kind=_kind(operation['phase'])
    sender=intent['professional_sender'] if kind=='professional_review' else intent['patient_sender']
    event=inspect_incoming(raw,signature,app_secret=app_secret,digest_key=digest_key,
        clinic_id=intent['clinic_id'],phone_id=intent['phone_id'],sender=sender,now=now)
    matches=[]
    for message in messages:
        if message.get('state')!='ACCEPTED' or message.get('phase')!=operation['phase']:continue
        plan=build_message(operation,kind,digest_key,sender,presentation=message['presentation'])
        if (message['message_key']!=plan.message_key or message['payload']!=plan.payload
                or message['actions']!=list(plan.actions) or instant(message['expires_at'])!=plan.expires_at
                or message.get('kind')!=kind or message.get('plan_sha256')!=plan.plan_sha256
                or message.get('operation_revision')!=operation['revision']):continue
        for action in plan.actions:
            if event.get('token')==action['token']:
                matches.append(verify_action(event,action,digest_key=digest_key,now=now,
                    prompt_id=message['provider_id'],prompt_sent_at=message['attempted_at']))
    if len(matches)!=1:raise PermissionError('Unique canonical accepted prompt required')
    return matches[0]


def verify_change_evidence(store,operation,*,app_secret,digest_key,now):
    """Replay only the new episode, independently from original CREATE evidence."""
    try:
        from .v8_booking_changes import transition
        intent,state=_validated(operation);now=instant(now)
        if not instant(intent['opened_at'])<=now<instant(intent['expires_at']):return False
        bundle=store.evidence(operation['intent']['change_id'])
        inbox={row['event_digest']:row for row in bundle['inbox']}
        wanted=[intent['request_event_digest']]+([state['selection_event_digest']] if intent['kind']=='RESCHEDULE' else [])
        wanted+=[state['confirmation_event_digest']]+([state['professional_event_digest']] if intent['kind']=='RESCHEDULE' else [])
        if len(set(wanted))!=len(wanted) or not all(x in inbox for x in wanted):return False
        request=inbox[wanted[0]]
        event=inspect_incoming(request['raw'],request['signature'],app_secret=app_secret,digest_key=digest_key,
            clinic_id=intent['clinic_id'],phone_id=intent['phone_id'],sender=intent['patient_sender'],now=now)
        if (event['kind']!=('REQUEST_CANCEL' if intent['kind']=='CANCEL' else 'REQUEST_RESCHEDULE')
                or event['event_digest']!=wanted[0] or event['provider_event_id']!=intent['request_provider_id']
                or iso(event['timestamp'])!=intent['request_at']
                or not instant(intent['original_verified_at'])<instant(event['timestamp'])
                or any(reference in intent['original_proof_digests'] for reference in wanted)):return False
        replay=dict(intent=deepcopy(intent),revision=0,
            phase='CANCEL_REVIEW' if intent['kind']=='CANCEL' else 'OFFERED',
            state=dict(selected_slot=None,selection_event_digest=None,confirmation_event_digest=None,
                professional_event_digest=None,patient_last_user_at=intent['request_at'],
                professional_last_user_at=intent['professional_window_at']))
        provider_ids={event['provider_event_id']};previous=instant(event['timestamp'])
        for reference in wanted[1:]:
            raw=inbox[reference]
            # Reconstruct the actual persisted pre-transition state to preserve the
            # professional's own original 24h message window in canonical plans.
            events=[x for x in bundle['events'] if x.get('event_digest')==reference]
            if len(events)!=1:return False
            before=events[0]['before']
            if (before['intent']!=intent or before['phase']!=replay['phase']
                    or before['state']!=replay['state'] or before['revision']!=replay['revision']):return False
            verified=verify_reply(before,bundle['messages'],raw['raw'],raw['signature'],
                app_secret=app_secret,digest_key=digest_key,now=now)
            if (verified['event_digest']!=reference or verified['provider_event_id'] in provider_ids
                    or instant(verified['timestamp'])<previous):return False
            result=transition(before,verified,now=now)
            if events[0]['after']!=result:return False
            replay=dict(intent=intent,revision=before['revision']+1,**result)
            previous=instant(verified['timestamp']);provider_ids.add(verified['provider_event_id'])
        return replay['phase']=='READY' and replay['state']==state and operation['phase'] in ('READY','ATTEMPTED','UNKNOWN')
    except Exception:return False
