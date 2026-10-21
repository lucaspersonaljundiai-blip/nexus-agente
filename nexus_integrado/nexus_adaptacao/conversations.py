"""Roteiro de mensagens seguro e *somente simulado* para o Assistente NEXUS.

Não identifica o paciente, não transmite mensagens, não se conecta ao WhatsApp,
não persiste conversas, nem modifica calendários externos. Todas as alterações
confirmadas afetam APENAS uma SimulatedAgenda em memória.

Para produção serão necessários: autenticação forte do remetente, consentimento,
identificador de oferta na mensagem, persistência transacional/idempotência global,
freshness de calendário + escrita condicionada (ETag) e serviço de transporte.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime
from threading import RLock
import re
import unicodedata
from zoneinfo import ZoneInfo

from .rules import _ensure_aware
from .workflow import Offer, SimulatedAgenda


@dataclass(frozen=True)
class ChatTurn:
    status: str
    text: str
    offer_id: str | None = None
    selected_slot_id: str | None = None
    freed_slot_id: str | None = None


@dataclass
class _Conversation:
    offer_id: str
    phase: str = "choice"  # choice / confirm / human / completed / closed
    selected_slot_id: str | None = None


def _normalize(text: str) -> str:
    ascii_text = ''.join(c for c in unicodedata.normalize('NFKD', text.casefold())
                         if not unicodedata.combining(c))
    return re.sub(r'\s+', ' ', ascii_text.strip())


def _choice_index(text: str) -> int | None:
    """Somente escolhas explícitas e não ambíguas; nunca interpretar horário solto."""
    normalized = _normalize(text)
    expression = (r'(?:(?:quero|prefiro|escolho)\s+(?:(?:a|o)\s+)?'
                  r'(?:(?:opcao|horario|numero)\s+)?|'
                  r'(?:(?:a|o)\s+)?(?:opcao|horario|numero)\s+)')
    match = re.fullmatch(r'(?:' + expression + r')?([1-9][0-9]*)\.?', normalized)
    if not match:
        return None
    return int(match.group(1))


class SimulatedMessaging:
    """Adaptador de conversa, independente de canal e isolado por paciente.

    O número de mensagem é a escolha proposta; apenas CONFIRMAR/SIM na etapa
    seguinte confirma. Uma mensagem nunca agenda diretamente ao escolher '1'.
    """

    def __init__(self, agenda: SimulatedAgenda, *, timezone: str = "America/Sao_Paulo") -> None:
        self.agenda = agenda
        self._tz = ZoneInfo(timezone)
        self._tz_name = timezone
        self._lock = RLock()
        self.sessions: dict[str, _Conversation] = {}
        # Identificadores únicos dos canais. NÃO armazena texto original ou telefones.
        self._processed: dict[tuple[str, str], ChatTurn] = {}

    def _display(self, offer: Offer, slot_id: str) -> str:
        slot = offer.slot_snapshots[slot_id]
        return slot.start.astimezone(self._tz).strftime('%d/%m/%Y às %H:%M')

    def _list(self, offer: Offer) -> str:
        message = self.agenda.offer_message(offer.offer_id, timezone=self._tz_name)
        if offer.original_booking_id is None:
            message = message.replace('Surgiram opções de antecipação:',
                                      'Encontramos horários para seu atendimento:', 1)
        return (message + '\nResponda com o NÚMERO da opção. '
                'Para recusar, escreva RECUSAR; para não receber novas ofertas, PARAR. '
                'Para falar com a recepção, HUMANO.')

    def _confirmation(self, offer: Offer, slot_id: str) -> str:
        return (f'Você escolheu {self._display(offer, slot_id)}. '
                'Deseja confirmar esta opção? Responda CONFIRMAR ou SIM. '
                'Para escolher outra, responda VOLTAR. Ainda sujeito à disponibilidade.')

    def _active_prompt(self, session: _Conversation, offer: Offer) -> ChatTurn:
        if session.phase == 'human':
            return ChatTurn('human_required',
                            'É necessário atendimento humano. Nesta simulação, nenhum aviso foi enviado.',
                            offer.offer_id)
        if session.phase == 'confirm' and session.selected_slot_id:
            return ChatTurn('awaiting_confirmation',
                            self._confirmation(offer, session.selected_slot_id),
                            offer.offer_id, session.selected_slot_id)
        return ChatTurn('options', self._list(offer), offer.offer_id)

    def begin_offer(self, offer_id: str, *, now: datetime) -> ChatTurn:
        """Prepara um texto; não envia para o paciente nem reserva a vaga."""
        _ensure_aware(now)
        with self._lock:
            with self.agenda.lock:
                offer = self.agenda.offers[offer_id]
                patient = self.agenda.patients[offer.patient_token]
                if not patient.contact_authorized:
                    return ChatTurn('blocked', 'Contato não autorizado.')
                if offer.status != 'pending' or now >= offer.expires_at:
                    return ChatTurn('expired', 'Esta oferta não está mais disponível.')
                session = self.sessions.get(offer.patient_token)
                if session and session.offer_id != offer_id:
                    previous = self.agenda.offers[session.offer_id]
                    if previous.status == 'pending' and now < previous.expires_at:
                        return ChatTurn('busy', 'Já existe uma oferta em andamento.', previous.offer_id)
                if session is None or session.offer_id != offer_id:
                    session = _Conversation(offer_id)
                    self.sessions[offer.patient_token] = session
                return self._active_prompt(session, offer)

    def begin(self, patient_token: str, *, now: datetime, ttl_minutes: int = 20) -> ChatTurn:
        """Cria uma oferta com TODAS as opções válidas, sem envio real."""
        _ensure_aware(now)
        with self._lock:
            with self.agenda.lock:
                patient = self.agenda.patients.get(patient_token)
                if patient is None or not patient.contact_authorized:
                    return ChatTurn('blocked', 'Nenhuma oferta autorizada para este contato.')
                session = self.sessions.get(patient_token)
                if session:
                    previous = self.agenda.offers[session.offer_id]
                    if previous.status == 'pending' and now < previous.expires_at:
                        return self._active_prompt(session, previous)
                offer = self.agenda.create_offer(patient_token, now=now, ttl_minutes=ttl_minutes)
                if offer is None:
                    return ChatTurn('no_options', 'No momento não há horários compatíveis.')
                return self.begin_offer(offer.offer_id, now=now)

    def begin_for_vacancy(self, slot_id: str, *, now: datetime) -> ChatTurn:
        """Escolhe candidato para uma vaga na simulação e prepara a mensagem."""
        _ensure_aware(now)
        with self._lock:
            offer = self.agenda.next_offer_for_vacancy(slot_id, now=now)
            if offer is None:
                return ChatTurn('no_candidate', 'Não há interessados compatíveis com esta vaga.')
            return self.begin_offer(offer.offer_id, now=now)

    def receive(self, patient_token: str, inbound_id: str, message: str,
                *, now: datetime, reference_offer_id: str | None = None) -> ChatTurn:
        """Processa um texto autenticado pelo chamador (autenticação não inclusa).

        ``reference_offer_id`` vincula uma resposta ao convite correspondente;
        conectores de produção DEVEM exigir tal vínculo autenticado.
        """
        _ensure_aware(now)
        if not inbound_id or not isinstance(message, str):
            raise ValueError('Identificador da mensagem e texto são obrigatórios')
        if len(message) > 2000:
            raise ValueError('Mensagem muito longa')
        key = (patient_token, inbound_id)
        with self._lock:
            if key in self._processed:
                return self._processed[key]
            result = self._receive_once(patient_token, message, now, reference_offer_id)
            self._processed[key] = result
            return result

    def _receive_once(self, patient_token: str, message: str, now: datetime,
                      reference_offer_id: str | None) -> ChatTurn:
        with self.agenda.lock:
            patient = self.agenda.patients.get(patient_token)
            if patient is None:
                return ChatTurn('blocked', 'Não foi possível localizar uma oferta ativa.')
            norm = _normalize(message)
            session = self.sessions.get(patient_token)
            offer = self.agenda.offers[session.offer_id] if session else None
            if norm in {'parar', 'stop', 'sair', 'nao quero receber mensagens'}:
                self.agenda.patients[patient_token] = replace(patient, contact_authorized=False)
                if offer and offer.status == 'pending':
                    self.agenda.respond(offer.offer_id, None, now=now)
                if session:
                    session.phase = 'closed'
                return ChatTurn('opted_out',
                                'Preferência de contato desativada nesta simulação. '
                                'Nenhuma mensagem real foi enviada.',
                                offer.offer_id if offer else None)
            if not patient.contact_authorized:
                return ChatTurn('blocked', 'O contato está desativado.')
            if session is None or offer is None:
                return ChatTurn('no_active_offer', 'Não há oferta ativa. Consulte a recepção.')
            if reference_offer_id is not None and reference_offer_id != session.offer_id:
                return ChatTurn('wrong_offer', 'Esta resposta é de outra oferta. Nenhuma alteração feita.')
            if session.phase == 'completed' and offer.status == 'accepted':
                return ChatTurn('already_completed', 'Este atendimento já foi tratado na simulação.',
                                offer.offer_id, offer.selected_slot_id, offer.freed_slot_id)
            if session.phase in {'closed', 'human'}:
                return ChatTurn('closed', 'Esta conversa foi encerrada sem nova alteração.', offer.offer_id)
            if now >= offer.expires_at or offer.status != 'pending':
                if offer.status == 'pending':
                    self.agenda.respond(offer.offer_id, None, now=now)
                session.phase = 'closed'
                return ChatTurn('expired', 'Esta oferta expirou ou foi alterada. Nenhuma mudança realizada.',
                                offer.offer_id)
            if norm in {'humano', 'atendente', 'recepcao', 'falar com atendente'}:
                session.phase = 'human'
                return ChatTurn('human_required',
                                'Solicitação separada para atendimento humano nesta simulação; '
                                'a recepção ainda não foi notificada.', offer.offer_id)
            if norm in {'recusar', 'nao quero', 'nenhuma opcao'}:
                self.agenda.respond(offer.offer_id, None, now=now)
                session.phase = 'closed'
                return ChatTurn('declined', 'Tudo bem. Sua marcação original não foi alterada.',
                                offer.offer_id)
            if norm == 'voltar' or (norm in {'nao', 'n'} and session.phase == 'confirm'):
                session.phase = 'choice'
                session.selected_slot_id = None
                return ChatTurn('options', self._list(offer), offer.offer_id)
            if norm in {'confirmar', 'sim', 's'}:
                if session.phase != 'confirm' or not session.selected_slot_id:
                    return ChatTurn('selection_required',
                                    'Antes da confirmação, selecione uma opção pelo número.', offer.offer_id)
                selected = session.selected_slot_id
                decision = self.agenda.respond(offer.offer_id, selected, now=now)
                session.phase = 'completed' if decision.status in {'confirmed', 'already_confirmed'} else 'closed'
                if session.phase == 'completed':
                    return ChatTurn('confirmed_simulated',
                                    f'SIMULAÇÃO: sua escolha de {self._display(offer, selected)} '
                                    'foi registrada na agenda fictícia. '
                                    'Nenhuma consulta real foi modificada.',
                                    offer.offer_id, selected, decision.freed_slot_id)
                return ChatTurn('unavailable',
                                'O horário deixou de estar disponível. Nenhuma remarcação foi feita. '
                                'Procure uma nova oferta.', offer.offer_id)
            if norm in {'nao', 'n'} and session.phase == 'choice':
                self.agenda.respond(offer.offer_id, None, now=now)
                session.phase = 'closed'
                return ChatTurn('declined', 'A oferta foi recusada; nenhuma marcação foi alterada.',
                                offer.offer_id)
            index = _choice_index(norm)
            if index is not None and 1 <= index <= len(offer.option_ids):
                chosen = offer.option_ids[index-1]
                session.selected_slot_id = chosen
                session.phase = 'confirm'
                return ChatTurn('awaiting_confirmation', self._confirmation(offer, chosen),
                                offer.offer_id, chosen)
            return ChatTurn('unclear',
                            'Não consegui identificar uma opção com segurança. '
                            'Responda com o número desejado, RECUSAR ou HUMANO.',
                            offer.offer_id)
