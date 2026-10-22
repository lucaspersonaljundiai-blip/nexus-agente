"""Prévia offline: envelope Meta ASSINADO -> briefing odontológico FICTÍCIO.

Não adiciona rota, não envia WhatsApp, não grava dados e não reserva horários.
Aceita um evento assinado de cada vez, exclusivamente número/sender de teste,
usando o estado fornecido pelo operador (sem armazenamento de sessão).
Nunca usar informações de pacientes reais como dados de demonstração.
"""
from __future__ import annotations

import hmac
import json
import re

from .integration_envelope import (
    inspect_signed_webhook, _reject_duplicate_json_fields,
)
from .whatsapp_briefing_lab import (
    BriefingState, BriefingTurn, advance_briefing,
)

_TEST_NUMBER = "1368227223044885"
_SENDER = re.compile(r"[0-9]{5,20}\Z")
# Lista curta de entradas do simulador, para evitar anexos/dados clínicos reais.
_ALLOWED_TEST_INPUTS = frozenset({
    "NEXUS DEMO", "avaliacao ficticia", "retorno ficticio",
    "1", "2", "3", "radiografia ficticia", "HUMANO", "PARAR", "REINICIAR",
})


def preview_signed_meta_briefing(raw: bytes, signature: str, *,
                                secret: bytes, clinic_id: str,
                                test_phone_id: str, test_sender: str,
                                state: BriefingState) -> BriefingTurn:
    """Executa só o processamento fictício; nenhuma ação externa."""
    if test_phone_id != _TEST_NUMBER:
        raise PermissionError("Somente número de teste Meta")
    if not isinstance(test_sender, str) or not _SENDER.fullmatch(test_sender):
        raise ValueError("Remetente de teste inválido")
    if not isinstance(clinic_id, str) or not clinic_id:
        raise ValueError("Clínica de teste obrigatória")
    if not isinstance(state, BriefingState):
        raise TypeError("Estado fictício obrigatório")

    signed = inspect_signed_webhook(
        raw, signature, app_secret=secret,
        clinic_phone_ids={clinic_id: test_phone_id})
    if not signed["signature_verified"] or signed["item_count"] != 1:
        raise ValueError("Evento assinado inesperado")
    event = json.loads(raw, object_pairs_hook=_reject_duplicate_json_fields)
    entries = event["entry"]
    if len(entries) != 1 or len(entries[0]["changes"]) != 1:
        raise ValueError("Lote não permitido na prévia")
    content = entries[0]["changes"][0]["value"]
    if content["metadata"]["phone_number_id"] != test_phone_id:
        raise PermissionError("Canal não aprovado")
    messages = content.get("messages", [])
    if len(messages) != 1 or content.get("statuses"):
        raise ValueError("Apenas uma mensagem simulada por vez")
    message = messages[0]
    if (type(message) is not dict or message.get("type") != "text"
            or not isinstance(message.get("from"), str)
            or not hmac.compare_digest(message["from"], test_sender)):
        raise PermissionError("Remetente não aprovado")
    body = message.get("text", {}).get("body")
    if type(body) is not str or body not in _ALLOWED_TEST_INPUTS:
        raise ValueError("Somente frases fictícias e opções numeradas")
    # Entrada inicial apenas no contexto da simulação local, sem envio.
    if body == "NEXUS DEMO":
        from .whatsapp_briefing_lab import start_briefing
        return start_briefing()
    return advance_briefing(state, body)
