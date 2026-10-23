"""NEXUS: duas pessoas testando agendamento em CLINICA FICTICIA.

Modelo inteiramente offline para ensaiar o WhatsApp antes de permitir que
dois contatos reais autorizados testem o canal oficial da Meta.

- NENHUM contato, token de WhatsApp, paciente ou agenda real.
- As perguntas essenciais reutilizam whatsapp_briefing_lab.
- Seleção da opção NÃO faz reserva: a vaga é atribuída só ao CONFIRMAR.
- Uma única trava protege duas pessoas tentando confirmar a mesma vaga.
- Eventos duplicados são idempotentes; ID repetido com texto diferente falha.
- Este processo em memória não serve para produção: antes de teste externo,
  usar Postgres transacional, assinaturas Meta, allowlist e autorização.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from threading import RLock
import re

from .whatsapp_briefing_lab import (
    BriefingState, start_briefing, advance_briefing,
)

_TESTER = re.compile(r"mock\.tester\.[a-z0-9_-]{1,24}\Z")
_SLOT = re.compile(r"mock\.slot\.[a-z0-9_-]{1,32}\Z")
_MESSAGE_ID = re.compile(r"mock\.message\.[a-z0-9_-]{1,64}\Z")


@dataclass(frozen=True)
class MockSlot:
    slot_id: str
    label: str


@dataclass(frozen=True)
class BookingLabTurn:
    status: str
    text: str
    briefing: dict | None = None
    slot_id: str | None = None
    simulated_only: bool = True
    whatsapp_messages_sent: int = 0
    calendar_events_created: int = 0
    paid_ai_requests: int = 0


@dataclass
class _Session:
    phase: str = "briefing"
    briefing_state: BriefingState = field(default_factory=BriefingState)
    briefing: dict | None = None
    proposed_slot_id: str | None = None
    booked_slot_id: str | None = None
    offered_slot_ids: tuple[str, ...] = ()


class TwoTesterBookingLab:
    """Isolamento por tokens fictícios (NÃO representam autenticação real)."""

    def __init__(self, *, testers: tuple[str, ...],
                 slots: tuple[MockSlot, ...]):
        if (type(testers) is not tuple or not 2 <= len(testers) <= 5
                or len(set(testers)) != len(testers)
                or any(not isinstance(t, str) or
                       not _TESTER.fullmatch(t) for t in testers)):
            raise ValueError("Somente 2 a 5 participantes fictícios distintos")
        if (type(slots) is not tuple or not 2 <= len(slots) <= 25
                or len({s.slot_id for s in slots}) != len(slots)
                or any(not isinstance(s, MockSlot) or
                       not _SLOT.fullmatch(s.slot_id)
                       or not isinstance(s.label, str)
                       or not 1 <= len(s.label) <= 80
                       for s in slots)):
            raise ValueError("Vagas fictícias inválidas")
        self._testers = frozenset(testers)
        self._slots = slots
        self._lock = RLock()
        self._sessions: dict[str, _Session] = {}
        self._reservations: dict[str, str] = {}
        self._processed: dict[tuple[str, str], tuple[str, BookingLabTurn]] = {}

    def _allowed(self, tester: str) -> None:
        if tester not in self._testers:
            raise PermissionError("Participante não autorizado na simulação")

    def _menu(self, session: _Session) -> BookingLabTurn:
        available = [s for s in self._slots if s.slot_id not in self._reservations]
        # Keep each number bound to the menu actually shown to this tester.
        # Another tester's reservation must not renumber an outstanding menu.
        session.offered_slot_ids = tuple(s.slot_id for s in available)
        if not available:
            return BookingLabTurn(
                "no_options",
                "SIMULAÇÃO: não há mais horários fictícios disponíveis. "
                "Nenhuma consulta real foi marcada.")
        description = "; ".join(
            f"{i}. {s.label}" for i, s in enumerate(available, 1))
        return BookingLabTurn(
            "choose_slot",
            "SIMULAÇÃO — horários fictícios: " + description +
            ". Responda com o NÚMERO desejado. "
            "Em seguida será necessário CONFIRMAR. "
            "Digite HUMANO ou PARAR para encerrar.")

    def begin(self, tester: str) -> BookingLabTurn:
        with self._lock:
            self._allowed(tester)
            if tester not in self._sessions:
                self._sessions[tester] = _Session()
                opening = start_briefing()
                return BookingLabTurn(opening.status, opening.reply)
            session = self._sessions[tester]
            if session.phase == "briefing":
                return BookingLabTurn("briefing_in_progress",
                    "SIMULAÇÃO: responda à pergunta atual. "
                    "Para recomeçar do início, digite REINICIAR.")
            if session.phase == "booked":
                return BookingLabTurn("already_booked",
                                      "SIMULAÇÃO: um horário já foi confirmado.",
                                      slot_id=session.booked_slot_id)
            if session.phase in ("human", "closed"):
                return BookingLabTurn("closed", "SIMULAÇÃO encerrada.")
            if session.phase == "confirm":
                return BookingLabTurn("awaiting_confirmation",
                    "Digite CONFIRMAR para reservar o horário fictício escolhido "
                    "ou VOLTAR para ver as opções.")
            return self._menu(session)

    def receive(self, *, tester: str, message_id: str,
                message: str) -> BookingLabTurn:
        if not isinstance(message_id, str) or not _MESSAGE_ID.fullmatch(message_id):
            raise ValueError("Identificador de evento fictício inválido")
        if not isinstance(message, str) or len(message) > 500:
            raise ValueError("Mensagem fictícia inválida")
        with self._lock:
            self._allowed(tester)
            if tester not in self._sessions:
                raise PermissionError("Simulação não iniciada")
            key = (tester, message_id)
            if key in self._processed:
                original, result = self._processed[key]
                if original != message:
                    raise ValueError("Colisão de ID com conteúdo diferente")
                return result
            result = self._advance(self._sessions[tester], message.strip())
            self._processed[key] = (message, result)
            return result

    def _advance(self, s: _Session, text: str) -> BookingLabTurn:
        cmd = text.casefold()
        if cmd in ("parar", "stop", "sair", "humano", "atendente"):
            if s.phase == "booked":
                return BookingLabTurn("already_booked",
                                      "SIMULAÇÃO já concluída. "
                                      "Fale com o operador para recomeçar.",
                                      slot_id=s.booked_slot_id)
            s.phase = "human" if cmd in ("humano", "atendente") else "closed"
            return BookingLabTurn(
                "human_required" if s.phase == "human" else "stopped",
                "SIMULAÇÃO pausada; nenhum atendente foi notificado "
                "e nenhuma mensagem externa foi enviada.")
        if s.phase in ("human", "closed"):
            return BookingLabTurn("closed", "SIMULAÇÃO encerrada; nenhum envio.")
        if s.phase == "booked":
            return BookingLabTurn("already_booked",
                                  "SIMULAÇÃO já possui uma confirmação.",
                                  slot_id=s.booked_slot_id)
        if s.phase == "briefing":
            # Fase 1: contrato de três itens: motivo, primeira/retorno, exames.
            turn = advance_briefing(s.briefing_state, text)
            if turn.status == "briefing_ready":
                s.briefing = turn.briefing
                s.briefing_state = turn.state
                s.phase = "choice"
                menu = self._menu(s)
                return BookingLabTurn(menu.status, menu.text,
                                      briefing=s.briefing)
            s.briefing_state = turn.state
            return BookingLabTurn(turn.status, turn.reply)
        if cmd == "voltar":
            s.phase = "choice"
            s.proposed_slot_id = None
            return self._menu(s)
        if s.phase == "choice":
            if not cmd.isascii() or not cmd.isdecimal():
                return BookingLabTurn(
                    "invalid_choice", "Escolha o NÚMERO da opção fictícia.")
            idx = int(cmd)
            if not 1 <= idx <= len(s.offered_slot_ids):
                return BookingLabTurn(
                    "invalid_choice", "Essa opção não está disponível.")
            selected_id = s.offered_slot_ids[idx - 1]
            if selected_id in self._reservations:
                menu = self._menu(s)
                return BookingLabTurn(
                    "slot_taken",
                    "SIMULAÇÃO: esse horário não está mais disponível. " +
                    menu.text)
            slot = next(slot for slot in self._slots
                        if slot.slot_id == selected_id)
            s.proposed_slot_id = slot.slot_id
            s.phase = "confirm"
            return BookingLabTurn(
                "awaiting_confirmation",
                "SIMULAÇÃO: você escolheu " + slot.label +
                ". Responda CONFIRMAR ou VOLTAR.",
                slot_id=slot.slot_id)
        if s.phase == "confirm":
            if cmd != "confirmar":
                return BookingLabTurn(
                    "awaiting_confirmation",
                    "Responda CONFIRMAR ou VOLTAR. "
                    "Nenhum horário real foi reservado.")
            proposed = s.proposed_slot_id
            if not proposed:
                raise RuntimeError("Confirmação sem opção selecionada")
            if proposed in self._reservations:
                s.phase = "choice"
                s.proposed_slot_id = None
                menu = self._menu(s)
                return BookingLabTurn(
                    "slot_taken",
                    "SIMULAÇÃO: alguém confirmou esse horário primeiro. " +
                    menu.text)
            self._reservations[proposed] = next(
                tester for tester, session in self._sessions.items()
                if session is s)
            s.booked_slot_id = proposed
            s.phase = "booked"
            return BookingLabTurn(
                "confirmed_simulated",
                "SIMULAÇÃO: horário fictício confirmado. "
                "Nenhuma consulta real foi alterada.",
                briefing=s.briefing, slot_id=proposed)
        raise RuntimeError("Estado inválido da simulação")

    def summary(self) -> dict:
        with self._lock:
            return {
                "simulation_only": True,
                "testers_started": len(self._sessions),
                "fictional_slots_total": len(self._slots),
                "fictional_slots_booked": len(self._reservations),
                "confirmed_testers": sum(
                    s.phase == "booked" for s in self._sessions.values()),
                "no_double_bookings": (
                    len(self._reservations) == len(set(self._reservations))),
                "real_patient_data_stored": False,
                "fictional_briefing_in_memory": True,
                "whatsapp_messages_sent": 0,
                "calendar_events_created": 0,
                "paid_ai_requests": 0,
                "external_integration_enabled": False,
            }
