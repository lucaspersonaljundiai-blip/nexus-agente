"""WhatsApp Cloud API interactive request builder — DRY RUN ONLY.

Builds real Meta /{phone_number_id}/messages JSON shapes from an already
validated NEXUS menu. NO HTTP, token, outbound queue mutation, real patient
data retention, or confirmation. Never assume user consent from a click.

Production dispatch still needs a reviewed worker, consent and customer-service
window verification from a durable *authenticated* Meta inbound event, approved
templates outside that window, explicit clinic authorization, provider id
reconciliation and distributed idempotency/fencing.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import json
import re

from .channel_presentation import MenuChoice, plan_interactive_menu
from .rules import _ensure_aware

_PHONE = re.compile(r'[0-9]{8,15}\Z')
_PHONE_ID = re.compile(r'[0-9]{5,40}\Z')
_VERSION = re.compile(r'v[1-9][0-9]?\.0\Z')
_ITEM_ID = re.compile(r'[A-Za-z0-9_.:-]{1,160}\Z')
_MAX_AGE = timedelta(hours=24)
_CLOCK_SKEW = timedelta(seconds=30)


@dataclass(frozen=True)
class CloudInteractiveDraft:
    """Secret-free structural request; repr hides recipient and content."""

    clinic_id: str
    phone_number_id: str = field(repr=False)
    api_version: str
    recipient: str = field(repr=False)
    payload: dict = field(repr=False)
    recipient_window_expires_at: str
    action: str = 'POST'
    prepared_only: bool = True
    ready_for_automatic_send: bool = False

    def __repr__(self):
        return ('CloudInteractiveDraft(clinic_id={!r}, '
                'prepared_only=True, ready_for_automatic_send=False)'.format(
                    self.clinic_id))

    @property
    def url(self) -> str:
        return ('https://graph.facebook.com/'+self.api_version+'/'
                +self.phone_number_id+'/messages')

    def json_body(self) -> bytes:
        return json.dumps(self.payload,ensure_ascii=False,
                          allow_nan=False,separators=(',',':')).encode('utf-8')


class MetaCloudInteractiveBuilder:
    """Produces official Cloud API button/list shapes without any transport."""

    def __init__(self, *, clinic_id: str, phone_number_id: str, api_version: str):
        if type(clinic_id) is not str or not clinic_id.strip() or len(clinic_id)>128:
            raise ValueError('Clínica inválida')
        if type(phone_number_id) is not str or not _PHONE_ID.fullmatch(phone_number_id):
            raise ValueError('Identificador Meta do telefone inválido')
        if type(api_version) is not str or not _VERSION.fullmatch(api_version):
            raise ValueError('Versão Graph API inválida')
        self.clinic_id=clinic_id
        self.phone_number_id=phone_number_id
        self.api_version=api_version

    @staticmethod
    def _window(now, last_inbound_at, *, contact_authorized):
        _ensure_aware(now)
        _ensure_aware(last_inbound_at)
        if contact_authorized is not True:
            raise PermissionError('Autorização para contato ausente')
        age=now-last_inbound_at
        if age < -_CLOCK_SKEW or age >= _MAX_AGE:
            raise PermissionError('Janela de atendimento expirada ou inconsistente')
        # This check relies on a verified inbound timestamp passed by a
        # future authenticated ingress; caller assertions are NOT proof.
        return (last_inbound_at+_MAX_AGE).astimezone(timezone.utc).isoformat()

    def prepare(self, *, recipient: str, question: str,
                choices: tuple[MenuChoice, ...], page: int = 0,
                now: datetime, last_verified_inbound_at: datetime,
                contact_authorized: bool) -> CloudInteractiveDraft:
        if type(recipient) is not str or not _PHONE.fullmatch(recipient):
            raise ValueError('Destinatário inválido')
        expires=self._window(now,last_verified_inbound_at,
                             contact_authorized=contact_authorized)
        menu=plan_interactive_menu(question,choices,page=page)
        if menu['kind']=='button':
            entries=menu['buttons']
            if not 1<=len(entries)<=3 or any(
                    len(v['title'])>20 or not _ITEM_ID.fullmatch(v['id'])
                    for v in entries):
                raise ValueError('Botões incompatíveis com Cloud API')
            interactive={
                'type':'button','body':{'text':menu['body']},
                'action':{'buttons':[{
                    'type':'reply',
                    'reply':{'id':v['id'],'title':v['title']},
                } for v in entries]},
            }
        elif menu['kind']=='list':
            sections=menu['sections']
            rows=[row for section in sections for row in section['rows']]
            if (len(sections)!=1 or not 1<=len(rows)<=10
                    or any(not _ITEM_ID.fullmatch(row['id']) or
                           not 1<=len(row['title'])<=24 for row in rows)):
                raise ValueError('Lista incompatível com Cloud API')
            interactive={
                'type':'list','body':{'text':menu['body']},
                'action':{
                    'button':menu['button'],
                    'sections':[{
                        'title':section['title'],
                        'rows':[{'id':x['id'],'title':x['title']}
                                for x in section['rows']],
                    } for section in sections],
                },
            }
        else:
            raise ValueError('Tipo de menu não suportado')
        body={
            'messaging_product':'whatsapp',
            'recipient_type':'individual',
            'to':recipient,
            'type':'interactive',
            'interactive':interactive,
        }
        draft=CloudInteractiveDraft(
            self.clinic_id,self.phone_number_id,self.api_version,
            recipient,body,expires)
        if len(draft.json_body())>16*1024:
            raise ValueError('Mensagem maior que limite conservador')
        return draft


def inspect_meta_acceptance(raw: bytes, *, expected_recipient: str) -> dict:
    """Parse Meta's acceptance receipt, NEVER infer delivery/read.

    No credentials or network involved. This receipt MUST be correlated to an
    independently persisted outbound intent by the eventual authorized worker.
    """
    from .integration_envelope import _reject_duplicate_json_fields
    if type(expected_recipient) is not str or not _PHONE.fullmatch(expected_recipient):
        raise ValueError('Destinatário inválido')
    if type(raw) is not bytes or not 0<len(raw)<=4096:
        raise ValueError('Resposta Meta inválida')
    try:
        def reject_constant(_value):
            raise ValueError('Número JSON não finito')
        data=json.loads(raw,object_pairs_hook=_reject_duplicate_json_fields,
                        parse_constant=reject_constant)
        if type(data) is not dict or set(data)!={'messaging_product','contacts','messages'}:
            raise ValueError('Resposta Meta inesperada')
        if data['messaging_product']!='whatsapp':
            raise ValueError('Produto incompatível')
        recipients=data['contacts']
        messages=data['messages']
        if (type(recipients) is not list or len(recipients)!=1
                or type(messages) is not list or len(messages)!=1):
            raise ValueError('Resposta Meta sem identidade única')
        contact=recipients[0]
        msg=messages[0]
        if type(contact) is not dict or type(msg) is not dict:
            raise ValueError('Resposta Meta inválida')
        if contact.get('wa_id')!=expected_recipient:
            raise ValueError('Resposta de destinatário diferente')
        wamid=msg.get('id')
        if type(wamid) is not str or not re.fullmatch(r'wamid\.[A-Za-z0-9_.:/+=-]{4,512}',wamid):
            raise ValueError('ID de mensagem inválido')
        return {'provider_message_id':wamid,
                'provider_acceptance_recorded':True,
                'delivered':False,'read':False,
                'provider_status_webhook_required':True,
                'messages_sent_by_this_function':0}
    except (UnicodeDecodeError,TypeError,KeyError,ValueError,AttributeError):
        raise ValueError('Resposta Meta inválida ou ambígua') from None
