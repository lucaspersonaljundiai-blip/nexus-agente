"""Private V7 composition: complete intake before the existing two-click flow.

No public mount, grants, migrations or auto-start. The operator must provision
the new schema/assets and inject a current V6 booking runtime for a NEW run.
The completed V6 booking is never reopened or used as a new offer.
"""
from contextlib import closing
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from .v7_conversation import EXAM_ANSWERS, Message
from .v7_pg_conversation import V7PgConversation
from .v6_whatsapp_confirmation import confirmation_choice_id
from .v8_solo_medical_approval import approval_recorded, is_v8_run
from .v8_private_resume import ResumeSource, V8PrivateResume

LABELS = {'avaliacao_ficticia':'Avaliação','limpeza_ficticia':'Limpeza',
          'revisao_ficticia':'Revisão','primeira_consulta':'Primeira consulta',
          'retorno':'Retorno','sim':'Sim','nao':'Não','nao_sei':'Não sei',
          'radiografia_ficticia':'Radiografia','tomografia_ficticia':'Tomografia',
          'outro_exame_ficticio':'Outro'}
FIELDS = {'motive':'Motivo','visit':'Tipo','exams':'Exames','exam_kind':'Exame'}
MONTHS = 'janeiro fevereiro março abril maio junho julho agosto setembro outubro novembro dezembro'.split()
SLOT_CORRECTION = 'Para corrigir o horário, escolha outro na lista de horários.'


def briefing(state):
    if not state.ready or len(state.answers) not in (3,4):
        raise PermissionError('Completed questionnaire required')
    return 'Resumo da consulta de teste:\n'+'\n'.join(
        FIELDS[stage]+': '+LABELS[value] for stage, value in state.answers)


def slot_time(offer):
    stamp = datetime.fromisoformat(dict(offer.offer.options)[offer.selected_slot])
    if stamp.utcoffset() is None:
        raise ValueError('Exact time zone required')
    when = stamp.astimezone(ZoneInfo('America/Sao_Paulo'))
    date = f'{when.day} de {MONTHS[when.month-1]} de {when.year}'
    hours = {0:'meia-noite',1:'uma hora',2:'duas horas',12:'meio-dia'}.get(when.hour, f'{when.hour} horas')
    if when.minute:
        hours += f' e {when.minute} minutos'
    when_intro = {0:'à',1:'à',12:'ao'}.get(when.hour,'às')
    return when, f'{date}, {when_intro} {hours}, horário de Brasília'


def confirmation_speech(offer):
    if offer.state != 'CONFIRMED':
        raise PermissionError('Confirmed offer required')
    return f'Pronto, sua consulta está confirmada para {slot_time(offer)[1]}.'


def slot_review(state, offer):
    when, spoken_time = slot_time(offer)
    written = (briefing(state) + f'\nHorário escolhido: {when:%d/%m/%Y às %H:%M} (horário de Brasília).'
               f'\n{SLOT_CORRECTION}')
    answers = dict(state.answers)
    exam = EXAM_ANSWERS[('sim','nao','nao_sei').index(answers['exams'])]
    if 'exam_kind' in answers:
        exam += f" O exame escolhido é {LABELS[answers['exam_kind']].lower()}."
    spoken = (f'Você escolheu {spoken_time}. '
              f"O motivo da consulta é {LABELS[answers['motive']].lower()}. "
              f"Você escolheu {LABELS[answers['visit']].lower()}. {exam} {SLOT_CORRECTION} "
              'Se estiver tudo certo, toque em Confirmar horário.')
    return spoken, written


class V7PrivateFlow:
    def __init__(self, *, runtime, conversation, wire, resume_source=None, resumer=None):
        if (type(conversation) is not V7PgConversation
                or conversation.binding != (runtime.config.run_id,
                    runtime.binding['clinic_id'], runtime.sender_digest)
                or not callable(getattr(wire,'send',None))
                or not callable(getattr(wire,'media_permitted',None))):
            raise PermissionError('Exact private V7 composition required')
        if (resume_source is None) != (resumer is None):
            raise PermissionError('Exact private continuation required')
        if resume_source is not None and (
                not is_v8_run(runtime.config.run_id)
                or type(resume_source) is not ResumeSource
                or type(resumer) is not V8PrivateResume
                or resumer.binding != conversation.binding
                or resumer.calendar_id != runtime.binding['calendar_id']
                or resume_source.run_id == runtime.config.run_id):
            raise PermissionError('Exact private continuation required')
        self.runtime, self.conversation, self.wire = runtime, conversation, wire
        self.resume_source, self.resumer = resume_source, resumer
        runtime.pilot._menu_sender.bind_confirmation_context(self._confirmation_context)

    @property
    def audio_first(self):
        return is_v8_run(self.runtime.config.run_id)

    def _confirmation_context(self, offer):
        if (offer.offer.run_id != self.runtime.config.run_id
                or offer.offer.offer_ref != self.runtime.config.offer_ref
                or offer.offer.clinic_id != self.runtime.binding['clinic_id']
                or offer.offer.sender_digest != self.runtime.sender_digest):
            raise PermissionError('Foreign offer')
        return briefing(self.conversation.snapshot())

    def start_once(self):
        result = self.runtime.start_once()
        if result != 'STARTED':
            return 'V7_START_DENIED'
        if self.resume_source is not None:
            result = self.resumer.provision_once(self.resume_source)
            if result == 'RESUME_COMMIT_UNKNOWN_NO_RETRY':
                return 'V8_RESUME_COMMIT_UNKNOWN_NO_RETRY'
            # An existing transfer is a reconciliation case, not a fresh START.
            return 'V7_STARTED' if result == 'PROVISIONED' else 'V8_RESUME_HELD_NO_RETRY'
        result = self.conversation.provision_once(audio_enabled=True)
        return 'V7_STARTED' if result == 'PROVISIONED' else 'V7_HELD_PROVISION_REQUIRED'

    def tick_once(self):
        state = self.conversation.snapshot()
        result = self._tick_once(state)
        if (self.audio_first and state.audio_enabled and result in (
                'AUDIO_DELIVERY_FAILED','AUDIO_DELIVERY_UNCONFIRMED',
                'AUDIO_DELIVERY_MISSING','MEDIA_NOT_VERIFIED')):
            if self.conversation.auxiliary_state('voice_fallback') == 'ACCEPTED':
                return 'V8_WAITING_TEXT_FALLBACK'
            return self._auxiliary('voice_fallback', lambda: True)
        return result

    def _tick_once(self, state):
        if state.stage in ('held','stopped','human'):
            return 'V7_INTAKE_HELD'
        if not state.ready:
            if self.audio_first and state.phase == 'waiting' and state.voice_reply is not None:
                voice = state.voice_reply
                choice = self.wire.recognize(voice, stage=state.stage)
                return self.conversation.resolve_voice(voice, stage=state.stage, choice=choice)
            return self.conversation.send_next(send=self.wire.send,
                                               media_permitted=self.wire.media_permitted)
        v8_voice = self.audio_first and state.audio_enabled
        if self.resume_source is not None:
            if v8_voice:
                audio = self._before_text('resume_notice_audio', lambda: True)
                if audio is not None:
                    return audio
            if self.conversation.auxiliary_state('resume_notice_text') != 'ACCEPTED':
                return self._auxiliary('resume_notice_text', lambda: True)
        if v8_voice:
            audio = self._before_text('lookup_audio', lambda: True)
            if audio is not None:
                return audio
        for phase in (('lookup_text',) if self.audio_first else ('lookup_text','lookup_audio')):
            if self.conversation.auxiliary_state(phase)!='ACCEPTED':
                return self._auxiliary(phase,lambda:True)
        # Availability and TTL start here, after the final valid answer.
        # The existing durable offer reference prevents duplicate publication;
        # an expired/uncertain offer is not silently replaced with a new one.
        ref = self.runtime.config.offer_ref
        offer = (self.runtime.offers.current(ref)
                 or self.runtime.offers.confirmed_for_receipt(ref))
        if offer is None:
            if self.audio_first:
                if self._menu_state('SLOT') is not None:
                    return 'V7_OFFER_EXPIRED'
                r = self.runtime
                if r.clock()+timedelta(minutes=6) > r.config.closes_at:
                    return 'V8_OFFER_WINDOW_TOO_SHORT'
                if v8_voice and self.conversation.auxiliary_state('slots_audio') is None:
                    busy = r.offer_availability()
                    if not r.config.available_slots(r.binding,busy.blockers,now=r.clock()):
                        return 'V7_OFFER_HELD_NO_SEND'
                if v8_voice:
                    audio = self._before_text('slots_audio', lambda: True)
                    if audio is not None:
                        return audio
            if self.runtime.issue_offer_once() != 'ISSUED':
                return 'V7_OFFER_HELD_NO_SEND'
            offer = self.runtime.offers.current(ref)
            if offer is None:
                return 'V7_OFFER_HELD_NO_SEND'
        slot_state = self._menu_state('SLOT')
        if slot_state is None:
            if offer.state!='OFFERED':
                return 'V7_SLOT_TEXT_MISSING_HOLD'
            return self.runtime.tick_once()
        if slot_state!='ACCEPTED':
            return 'V7_SLOT_TEXT_HELD'
        if not self.audio_first and self.conversation.auxiliary_state('slots_audio')!='ACCEPTED':
            return self._auxiliary('slots_audio',lambda:self._menu_state('SLOT')=='ACCEPTED')
        offer = self.runtime.offers.current(ref) or self.runtime.offers.confirmed_for_receipt(ref)
        if offer is None:
            return 'V7_OFFER_EXPIRED'
        if offer.state=='OFFERED':
            return 'V7_WAITING_SELECTION'
        if self.audio_first:
            if offer.state == 'SELECTED':
                return self._send_slot_review(state, offer)
        else:
            confirm_state = self._menu_state('CONFIRM')
            if confirm_state is None:
                if offer.state!='SELECTED':
                    return 'V7_SUMMARY_TEXT_MISSING_HOLD'
                return self.runtime.tick_once()
            if confirm_state!='ACCEPTED':
                return 'V7_SUMMARY_TEXT_HELD'
            if self.conversation.auxiliary_state('summary_audio')!='ACCEPTED':
                return self._auxiliary('summary_audio',lambda:self._menu_state('CONFIRM')=='ACCEPTED')
        if offer.state!='CONFIRMED':
            return 'V7_WAITING_CONFIRMATION'
        if is_v8_run(self.runtime.config.run_id):
            pending = self.conversation.auxiliary_state('approval_pending')
            if pending is None:
                current_request = lambda: self.runtime.clock() < offer.offer.expires_at
                if v8_voice:
                    audio = self._before_text('approval_pending_audio', current_request)
                    if audio is not None:
                        return audio
                return self._auxiliary('approval_pending', current_request)
            if pending != 'ACCEPTED':
                return 'V8_APPROVAL_NOTICE_HELD'
            if not approval_recorded(self.runtime.connect, offer):
                return 'V8_WAITING_MEDICAL_APPROVAL'
        receipt = self._menu_state('RECEIPT')
        if receipt is None:
            # Existing runtime creates/reads back at most one booking and only
            # then sends its final receipt. No welcome sidecar is invoked.
            if v8_voice:
                outbox = self.runtime.pilot._menu_sender._outbox
                if not outbox.receipt_available(ref):
                    return self.runtime.tick_once(defer_receipt=True)
                audio = self._before_text('confirmed_audio', lambda: outbox.receipt_available(ref),
                                          speech=confirmation_speech(offer))
                if audio is not None:
                    return audio
                return self.runtime.pilot.send_booking_receipt_once(ref)
            return self.runtime.tick_once()
        if receipt!='ACCEPTED':
            return 'V7_FINAL_RECEIPT_HELD'
        if v8_voice:
            audio = self._before_text('end_audio', lambda: self._menu_state('RECEIPT')=='ACCEPTED')
            if audio is not None:
                return audio
        for phase in (('end_text',) if self.audio_first else ('confirmed_audio','end_text','end_audio')):
            if self.conversation.auxiliary_state(phase)!='ACCEPTED':
                return self._auxiliary(phase,lambda:self._menu_state('RECEIPT')=='ACCEPTED')
        return 'V7_COMPLETE'

    def _send_slot_review(self, state, offer):
        ref = offer.offer.offer_ref
        spoken, written = slot_review(state, offer)
        audio_revision = offer.review_audio_revision
        message = None
        if state.audio_enabled:
            if self.conversation.outbox_state(audio_revision) is None:
                message = Message('slot_review','audio',audio_revision,spoken)
            else:
                delivery = self.conversation.audio_delivery(audio_revision)
                if delivery != 'DELIVERED':
                    return delivery
        if message is None:
            text_state = self.conversation.outbox_state(offer.review_text_revision)
            if text_state == 'ACCEPTED':
                return 'V7_WAITING_CONFIRMATION'
            if text_state is not None:
                return 'V7_SUMMARY_TEXT_HELD'
            if self.runtime.offers.current(ref) != offer:
                return 'REVIEW_REPLACED'
            token = confirmation_choice_id(offer.offer, offer.selected_slot, offer.selection_event_digest,
                digest_key=self.runtime.digest_key, now=self.runtime.clock())
            message = Message('slot_review','text',offer.review_text_revision,written,token)
        result = self.conversation.send_slot_review(message, send=self.wire.send,
            media_permitted=self.wire.media_permitted,
            current_phase_authority=lambda:self.runtime.offers.current(ref)==offer)
        if result == 'DENIED' and self.runtime.offers.current(ref) != offer:
            return 'REVIEW_REPLACED'
        return result

    def _auxiliary(self, phase, authority, *, speech=None):
        return self.conversation.send_auxiliary(phase,send=self.wire.send,
            media_permitted=self.wire.media_permitted,current_phase_authority=authority,speech=speech)

    def _before_text(self, phase, authority, *, speech=None):
        state = self.conversation.auxiliary_state(phase)
        if state is None:
            if speech is not None:
                return self._auxiliary(phase, authority, speech=speech)
            return self._auxiliary(phase, authority)
        if state != 'ACCEPTED':
            return 'AUDIO_DELIVERY_FAILED'
        status = self.conversation.auxiliary_audio_delivery(phase)
        return None if status == 'DELIVERED' else status

    def _menu_state(self, kind):
        r = self.runtime
        with closing(r.connect()) as conn,conn,conn.cursor() as cur:
            cur.execute('SELECT state FROM nexus_v6_test.outbound_attempts '
                'WHERE run_id=%s AND clinic_id=%s AND sender_digest=%s AND offer_ref=%s AND menu_kind=%s',
                (*self.conversation.binding,r.config.offer_ref,kind))
            row = cur.fetchone()
            return row[0] if row else None
