"""Pure, opt-in interactive WhatsApp buttons for the fictional NEXUS pilot.

No network, database, patient identifiers, or AI calls. Button IDs are tied
explicitly to their questionnaire stage so older buttons cannot silently
answer a different question. The 5-slot menu stays text-only until a distinct
list-picker change is reviewed. This module never sends invitation templates.
"""
from __future__ import annotations

from collections.abc import Mapping


# Exact sender prompts are produced by family_pilot_pg._patient_turn.
# Each title is at most 20 characters and each prompt has at most 3 buttons.
_BUTTON_PROMPTS = (
    (("BEM-VINDO A CLINICA FICTICIA.", "Motivo ficticio:"),
     (("NX_MOT_1", "Avaliação"), ("NX_MOT_2", "Limpeza"),
      ("NX_MOT_3", "Revisão"))),
    (("E primeira consulta", "Responda 1 para primeira"),
     (("NX_VIS_1", "Primeira consulta"), ("NX_VIS_2", "Retorno"))),
    (("Vai apresentar exames?", "Responda 1 para sim"),
     (("NX_EXA_1", "Sim"), ("NX_EXA_2", "Não"),
      ("NX_EXA_3", "Não sei"))),
    (("Qual exame ficticio?", "Exame ficticio:"),
     (("NX_KIND_1", "Radiografia"), ("NX_KIND_2", "Tomografia"),
      ("NX_KIND_3", "Outro"))),
    (("Voce escolheu ", "Responda CONFIRMAR ou VOLTAR."),
     (("NX_CONF_CONFIRMAR", "Confirmar"),
      ("NX_CONF_VOLTAR", "Voltar"))),
)

_CHOICES: dict[str, dict[str, str]] = {
    "motive": {f"NX_MOT_{i}": str(i) for i in (1, 2, 3)},
    "visit": {f"NX_VIS_{i}": str(i) for i in (1, 2)},
    "exams": {f"NX_EXA_{i}": str(i) for i in (1, 2, 3)},
    "exam_kind": {f"NX_KIND_{i}": str(i) for i in (1, 2, 3)},
    "confirm": {"NX_CONF_CONFIRMAR": "CONFIRMAR", "NX_CONF_VOLTAR": "VOLTAR"},
}


def resolve_button_choice(stage: str, body: str) -> str | None:
    """Map only the current stage's quick reply ID to the legacy answer.

    Ordinary user-typed text is unchanged. None means a stale, unsupported
    or wrong-stage NEXUS button; caller must not advance the consultation.
    """
    if not body.startswith("NX_"):
        return body
    return _CHOICES.get(stage, {}).get(body)


def build_reply_payload(to: str, reply: str, *, interactive: bool = False) -> dict:
    """Build a Meta Cloud API message; never transmit it.

    The existing free-text output remains the default. Only exact, fixed
    fictional prompts can become interactive messages. Empty/long/unknown
    prompts retain the original text path, preserving the sender contract.
    """
    if not isinstance(to, str) or not isinstance(reply, str) or not reply:
        raise ValueError("Invalid sandbox reply")
    base = {"messaging_product": "whatsapp", "recipient_type": "individual", "to": to}
    if interactive and len(reply) <= 1024:
        for prefixes, options in _BUTTON_PROMPTS:
            if any(reply.startswith(prefix) for prefix in prefixes):
                return {
                    **base,
                    "type": "interactive",
                    "interactive": {
                        "type": "button",
                        "body": {"text": reply},
                        "footer": {"text": "SIMULAÇÃO · para sair, envie PARAR"},
                        "action": {"buttons": [
                            {"type": "reply", "reply": {"id": button_id, "title": title}}
                            for button_id, title in options
                        ]},
                    },
                }
    return {**base, "type": "text", "text": {"body": reply}}
