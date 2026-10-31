"""Default-off, scoped read navigation, reusing current agenda/briefing readers.

Protected host supplies an explicit clinician assignment; role MEDICO alone is
not this assignment. No history bridge, audit exposure, writes or human dispatch.
All response delivery still uses existing consent and outbox controls.
"""
from dataclasses import dataclass
import hashlib,hmac,json,re
from .family_briefing_pg import FamilyBriefingPG
from .family_pilot_buttons import build_slot_menu
from .preference_polls import professional_menu

@dataclass(frozen=True)
class DoctorMenuBinding:
    clinic: str
    professional: str
    contact_digest: str

class FamilyDoctorMenuPG:
    def __init__(self,*,binding,agenda,still_active,enabled=False):
        from .family_cancel_integration_pg import FamilyCancelIntegrationPG
        if (type(binding) is not DoctorMenuBinding or type(agenda) is not FamilyCancelIntegrationPG
                or not callable(still_active) or type(enabled) is not bool
                or any(type(v) is not str or not v for v in (binding.clinic,binding.professional))
                or type(binding.contact_digest) is not str or not re.fullmatch('[0-9a-f]{64}',binding.contact_digest)):
            raise ValueError('Explicit protected doctor assignment required')
        self._history=None
        self.binding=binding;self.agenda=agenda;self.enabled=enabled;self.active=still_active
        self.provider=agenda.provider
        self.preparer=FamilyBriefingPG(provider=self.provider,clinic=binding.clinic,
            doctor_digest=binding.contact_digest,still_active=still_active,enabled=enabled)
    def _authorize(self,cur,clinic,contact):
        b=self.binding
        if not self.enabled or self.active() is not True or (clinic,contact)!=(b.clinic,b.contact_digest):
            raise PermissionError('Doctor navigation unavailable')
        if cur.connection.autocommit is not False:raise PermissionError('Transaction required')
        from .google_create_origin_release import SHARED_OCCUPANCY_LOCK_SQL,occupancy_lock_key
        cur.execute(SHARED_OCCUPANCY_LOCK_SQL,(occupancy_lock_key(clinic,b.professional),))
        cur.execute('SELECT role,consent_confirmed FROM nexus_family_pilot_contacts WHERE clinic_id=%s AND contact_digest=%s FOR SHARE',(clinic,contact))
        if cur.fetchone()!=('MEDICO',True):raise PermissionError('Doctor consent required')
        config,_,_=self.provider._config(cur,clinic)
        authority=getattr(self.provider,'_current_read_authority',None)
        if ((config.clinic_id,config.practitioner.professional_id)!=(clinic,b.professional)
                or authority is None or authority(cur,config,authority._binding) is not True):
            raise PermissionError('Current scoped READ required')
    def code(self,key,action):
        if type(key) is not bytes or len(key)<32:raise ValueError('Protected digest key required')
        b=self.binding
        raw=json.dumps(['doctor-read-v1',b.clinic,b.professional,b.contact_digest,action],separators=(',',':')).encode()
        digest=hmac.new(key,raw,hashlib.sha256).hexdigest()
        # Explicit read-only namespace; 224 MAC bits remain, no patient ID exposed.
        if action.startswith('history:'):digest='a1570a11'+digest[8:]
        return 'NXS1.'+digest
    def turn(self,cur,*,clinic,contact,text,input_kind,digest_key,reply_plan):
        self._authorize(cur,clinic,contact)
        reply_plan.clear()
        if text in ('AGENDA','RESUMO') and input_kind=='text':
            return self.agenda.doctor_view(cur,clinic,contact)
        poll=professional_menu()
        action=None
        if input_kind in ('list_reply','button_reply'):
            action=next((o.id for o in poll.options if hmac.compare_digest(text,self.code(digest_key,o.id))),None)
        if text in ('MENU','NEXUS MEDICO','ACEITO') and input_kind=='text':
            body=poll.question+' Para agenda atual, envie AGENDA.'
            reply_plan.update(build_slot_menu(body,tuple((self.code(digest_key,o.id),o.label) for o in poll.options)))
            return body
        if action=='history':
            if self._history is not None:
                return self._history.turn(cur,text=text,listing=True,code=lambda action:self.code(digest_key,action),reply_plan=reply_plan)
            return 'Historico clinico nao esta conectado a este canal. Nenhum historico ou registro de auditoria foi exibido. Envie MENU para voltar.'
        if input_kind in ('list_reply','button_reply') and text.startswith('NXS1.a1570a11'):
            if self._history is not None:
                return self._history.turn(cur,text=text,listing=False,code=lambda action:self.code(digest_key,action),reply_plan=reply_plan)
            return 'Historico indisponivel neste canal. Envie MENU.'
        if action=='team':
            return 'Para falar com a equipe, use o canal habitual da clinica. Nenhuma notificacao foi enviada automaticamente. Envie MENU para voltar.'
        # Appointment tokens are accepted only if the same due/current/consenting
        # booking still exists in the authorized scope. No queued stale text read.
        if action=='briefing' or (input_kind in ('list_reply','button_reply') and text.startswith('NXS1.')):
            professional,prepared=self.preparer.candidates_in_transaction(cur)
            if professional!=self.binding.professional:raise PermissionError('Professional changed')
            if action=='briefing':
                if not prepared:return 'Nenhum briefing de consulta atual disponivel nesta janela. Envie AGENDA ou MENU.'
                if len(prepared)>5:return 'Mais de cinco consultas nesta janela; selecao indisponivel neste canal. Envie AGENDA.'
                body='Escolha a consulta atual para ver somente os tres campos do briefing.'
                reply_plan.update(build_slot_menu(body,tuple((self.code(digest_key,'booking:'+identity),payload['starts']) for identity,_,payload in prepared)))
                return body
            match=[body for identity,body,_ in prepared if hmac.compare_digest(text,self.code(digest_key,'booking:'+identity))]
            if len(match)==1:return match[0]
        return 'Menu ou consulta indisponivel. Envie MENU para consultar novamente; nenhum agendamento foi alterado.'
