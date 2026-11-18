"""Private V7 composition: complete intake before the existing two-click flow.

No public mount, grants, migrations or auto-start. The operator must provision
the new schema/assets and inject a current V6 booking runtime for a NEW run.
The completed V6 booking is never reopened or used as a new offer.
"""
from contextlib import closing
from .v7_pg_conversation import V7PgConversation

LABELS = {'avaliacao_ficticia':'Avaliação','limpeza_ficticia':'Limpeza',
          'revisao_ficticia':'Revisão','primeira_consulta':'Primeira consulta',
          'retorno':'Retorno','sim':'Sim','nao':'Não','nao_sei':'Não sei',
          'radiografia_ficticia':'Radiografia','tomografia_ficticia':'Tomografia',
          'outro_exame_ficticio':'Outro'}
FIELDS = {'motive':'Motivo','visit':'Tipo','exams':'Exames','exam_kind':'Exame'}


def briefing(state):
    if not state.ready or len(state.answers) not in (3,4):
        raise PermissionError('Completed questionnaire required')
    return 'Resumo da consulta de teste:\n'+'\n'.join(
        FIELDS[stage]+': '+LABELS[value] for stage, value in state.answers)


class V7PrivateFlow:
    def __init__(self, *, runtime, conversation, wire, medical_review=None):
        if (type(conversation) is not V7PgConversation
                or conversation.binding != (runtime.config.run_id,
                    runtime.binding['clinic_id'], runtime.sender_digest)
                or not callable(getattr(wire,'send',None))
                or not callable(getattr(wire,'media_permitted',None))):
            raise PermissionError('Exact private V7 composition required')
        if medical_review is not None:
            from .v8_v7_review import V8V7Review
            if (type(medical_review) is not V8V7Review
                    or medical_review.entrada.sessao != runtime.config.run_id
                    or medical_review.entrada.linha != runtime.pilot._ingress._test_phone_number_id
                    or medical_review.paciente != runtime.config.recipient):
                raise PermissionError('Exact private V8 review required')
            runtime.bind_professional_review(reviewed=lambda offer:
                medical_review.decision(offer) == 'aprovar pedido')
        self.runtime, self.conversation, self.wire = runtime, conversation, wire
        self.medical_review = medical_review
        runtime.pilot._menu_sender.bind_confirmation_context(self._confirmation_context)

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
        result = self.conversation.provision_once(audio_enabled=True,
            medical_review_required=self.medical_review is not None)
        return 'V7_STARTED' if result == 'PROVISIONED' else 'V7_HELD_PROVISION_REQUIRED'

    def tick_once(self):
        state = self.conversation.snapshot()
        if state.medical_review_required is not (self.medical_review is not None):
            return 'V8_REVIEW_BINDING_HELD'
        if state.stage in ('held','stopped','human'):
            return 'V7_INTAKE_HELD'
        if not state.ready:
            return self.conversation.send_next(send=self.wire.send,
                                               media_permitted=self.wire.media_permitted)
        for phase in ('lookup_text','lookup_audio'):
            if self.conversation.auxiliary_state(phase)!='ACCEPTED':
                return self._auxiliary(phase,lambda:True)
        # Availability and TTL start here, after the final valid answer.
        # The existing durable offer reference prevents duplicate publication;
        # an expired/uncertain offer is not silently replaced with a new one.
        ref = self.runtime.config.offer_ref
        offer = (self.runtime.offers.current(ref)
                 or self.runtime.offers.confirmed_for_receipt(ref))
        if offer is None:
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
        if self.conversation.auxiliary_state('slots_audio')!='ACCEPTED':
            return self._auxiliary('slots_audio',lambda:self._menu_state('SLOT')=='ACCEPTED')
        offer = self.runtime.offers.current(ref) or self.runtime.offers.confirmed_for_receipt(ref)
        if offer is None:
            return 'V7_OFFER_EXPIRED'
        if offer.state=='OFFERED':
            return 'V7_WAITING_SELECTION'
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
        if self.medical_review is not None:
            if self.conversation.auxiliary_state('medical_pending') != 'ACCEPTED':
                if self._confirmed_offer() != offer:
                    return 'V8_MEDICAL_REVIEW_OFFER_EXPIRED'
                return self._auxiliary('medical_pending',
                    lambda: self.runtime.clock() < offer.offer.expires_at)
            respostas = {stage: LABELS[value] for stage, value in state.answers}
            decision = self.medical_review.decision(offer)
            if decision == 'recusar pedido':
                return 'V8_MEDICAL_REVIEW_DECLINED'
            if decision != 'aprovar pedido':
                if self._confirmed_offer() != offer:
                    return 'V8_MEDICAL_REVIEW_OFFER_EXPIRED'
                self.medical_review.request_once(offer, respostas, agora=self.runtime.clock())
                return 'V8_WAITING_MEDICAL_REVIEW'
        receipt = self._menu_state('RECEIPT')
        if receipt is None:
            # Existing runtime creates/reads back at most one booking and only
            # then sends its final receipt. No welcome sidecar is invoked.
            return self.runtime.tick_once()
        if receipt!='ACCEPTED':
            return 'V7_FINAL_RECEIPT_HELD'
        if self.medical_review is not None:
            self.medical_review.schedule_verified_briefing(offer, respostas)
        for phase in ('confirmed_audio','end_text','end_audio'):
            if self.conversation.auxiliary_state(phase)!='ACCEPTED':
                return self._auxiliary(phase,lambda:self._menu_state('RECEIPT')=='ACCEPTED')
        if self.medical_review is not None:
            resultado = self.medical_review.dispatch_briefing(offer, relogio=self.runtime.clock,
                reserva_vigente=lambda: self.runtime.reviewed_booking_exists(offer))
            if resultado != 'V8_BRIEFING_DELIVERED':
                return resultado
        return 'V7_COMPLETE'

    def _confirmed_offer(self):
        offer = self.runtime.offers.current(self.runtime.config.offer_ref)
        return offer if offer is not None and offer.state == 'CONFIRMED' else None

    def _auxiliary(self, phase, authority):
        return self.conversation.send_auxiliary(phase,send=self.wire.send,
            media_permitted=self.wire.media_permitted,current_phase_authority=authority)

    def _menu_state(self, kind):
        r = self.runtime
        with closing(r.connect()) as conn,conn,conn.cursor() as cur:
            cur.execute('SELECT state FROM nexus_v6_test.outbound_attempts '
                'WHERE run_id=%s AND clinic_id=%s AND sender_digest=%s AND offer_ref=%s AND menu_kind=%s',
                (*self.conversation.binding,r.config.offer_ref,kind))
            row = cur.fetchone()
            return row[0] if row else None
