"""Fluxo deterministico de briefing odontologico (somente DEMONSTRACAO).

Este motor NAO e um receptor da Meta: sem API, envio, banco, agendamento,
cobranca, IA paga nem identificacao real. Nao conecte ao webhook de pacientes
sem controles externos de consentimento, origem, persistencia e revisao humana.

Registra apenas os tres itens essenciais de um briefing em memoria temporaria:
motivo, primeira consulta/retorno e exames (presenca e quais).
A validacao final reutiliza o contrato profissional_briefing.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
import unicodedata

from .briefing_contract import professional_briefing


@dataclass(frozen=True)
class BriefingState:
    phase: str = "motivo"
    motivo_consulta: str | None = None
    tipo_consulta: str | None = None
    possui_exames: bool | None = None
    quais_exames: tuple[str, ...] = ()
    # No contact number, name, Meta message ID, address or clinical diagnosis.


@dataclass(frozen=True)
class BriefingTurn:
    state: BriefingState
    status: str
    reply: str
    briefing: dict | None = None
    messages_sent: int = 0
    calendar_writes: int = 0


def _fold(text: str) -> str:
    return " ".join("".join(
        c for c in unicodedata.normalize("NFKD", text.casefold())
        if not unicodedata.combining(c)).strip().split())


def start_briefing() -> BriefingTurn:
    return BriefingTurn(
        BriefingState(), "awaiting_motive",
        "SIMULACAO NEXUS: qual e o motivo da consulta? "
        "Nao envie nome, telefone, documentos ou exames. "
        "Digite HUMANO ou PARAR para encerrar. "
        "Nenhum agendamento real sera realizado.")


def _finish(state: BriefingState) -> BriefingTurn:
    validated = professional_briefing({
        "motivo_consulta": state.motivo_consulta,
        "tipo_consulta": state.tipo_consulta,
        "possui_exames": state.possui_exames,
        "quais_exames": list(state.quais_exames),
    })
    return BriefingTurn(
        replace(state, phase="complete"), "briefing_ready",
        "SIMULACAO: recebemos os tres itens essenciais do briefing. "
        "A recepcao devera conferir os dados e a disponibilidade. "
        "Nenhuma consulta foi marcada ou alterada.",
        validated)


def advance_briefing(state: BriefingState, message: str) -> BriefingTurn:
    """Processa um unico turno ficticio; retorno sem efeitos colaterais."""
    if not isinstance(state, BriefingState) or not isinstance(message, str):
        raise TypeError("Estado ou mensagem invalida")
    if len(message) > 500:
        return BriefingTurn(state, "invalid_input",
                            "Resposta muito longa. Resuma a informacao, por favor.")
    answer = message.strip()
    folded = _fold(answer)
    if folded in ("parar", "stop", "sair"):
        return BriefingTurn(replace(state, phase="stopped"),
                            "stopped", "Simulacao encerrada, sem envio externo.")
    if folded in ("humano", "atendente", "recepcao"):
        return BriefingTurn(replace(state, phase="human"),
                            "human_required",
                            "Simulacao pausada para atendimento humano. "
                            "Nenhum atendente real foi notificado.")
    if folded in ("reiniciar", "recomecar"):
        return start_briefing()
    if state.phase in ("stopped", "human"):
        return BriefingTurn(state, "closed",
                            "Esta simulacao foi encerrada. "
                            "Digite REINICIAR para comecar de novo.")
    if state.phase == "complete":
        return BriefingTurn(state, "already_complete",
                            "Briefing ficticio ja concluido. "
                            "Digite REINICIAR para outro teste.")
    if not answer:
        return BriefingTurn(state, "invalid_input",
                            "Nao recebi sua resposta. Tente novamente.")
    if state.phase == "motivo":
        if len(answer) > 400:
            return BriefingTurn(state, "invalid_input",
                                "Resuma o motivo em ate 400 caracteres.")
        next_state = replace(state, phase="tipo", motivo_consulta=answer)
        return BriefingTurn(next_state, "awaiting_kind",
                            "E primeira consulta ou retorno? "
                            "Responda 1 para PRIMEIRA ou 2 para RETORNO.")
    if state.phase == "tipo":
        if folded not in ("1", "2"):
            return BriefingTurn(state, "invalid_choice",
                                "Responda somente 1 (primeira consulta) "
                                "ou 2 (retorno).")
        next_state = replace(state, phase="exames",
                             tipo_consulta="primeira_consulta" if folded == "1"
                             else "retorno")
        return BriefingTurn(next_state, "awaiting_exams",
                            "Voce pretende apresentar exames? "
                            "Responda 1 para SIM, 2 para NAO ou 3 para NAO SEI.")
    if state.phase == "exames":
        if folded not in ("1", "2", "3"):
            return BriefingTurn(state, "invalid_choice",
                                "Responda 1 (sim), 2 (nao) ou 3 (nao sei).")
        if folded == "1":
            return BriefingTurn(replace(state, phase="quais_exames",
                                        possui_exames=True),
                                "awaiting_exam_names",
                                "Quais exames pretende apresentar? "
                                "Descreva resumidamente. Se forem varios, "
                                "separe por ponto e virgula (;).")
        return _finish(replace(state, possui_exames=False if folded == "2"
                               else None, quais_exames=()))
    if state.phase == "quais_exames":
        exams = tuple(x.strip() for x in answer.split(";"))
        if not 1 <= len(exams) <= 10 or any(
                not x or len(x) > 120 for x in exams):
            return BriefingTurn(state, "invalid_input",
                                "Informe de 1 a 10 tipos de exame, "
                                "cada um com ate 120 caracteres.")
        presence_answers = {
            "sim", "tenho", "tenho sim", "sim tenho", "nao", "nao tenho",
            "tenho exame", "tenho exames", "tenho uns exames",
            "sim tenho exame", "sim tenho exames", "vou levar exames",
            "vou apresentar exames", "vou apresentar alguns exames",
            "nao tenho exames", "nao possuo exames", "nenhum exame", "sem exames",
            "nao sei", "ainda nao sei", "ainda nao", "talvez", "a confirmar",
            "preciso verificar", "nao tenho certeza", "nao lembro", "ok",
        }
        descriptions = tuple(" ".join(_fold(x).replace(",", " ").replace(
            ":", " ").strip(" .!?").split()) for x in exams)
        if any(not x or x.isdecimal() or x in presence_answers
               for x in descriptions):
            return BriefingTurn(state, "awaiting_exam_names",
                                "Informe quais exames pretende apresentar, "
                                "por exemplo radiografia. Dizer apenas SIM "
                                "ou informar um numero nao descreve o exame. "
                                "Se nao souber, digite HUMANO para pausar.")
        return _finish(replace(state, possui_exames=True,
                               quais_exames=exams))
    raise ValueError("Etapa desconhecida; fluxo bloqueado")
