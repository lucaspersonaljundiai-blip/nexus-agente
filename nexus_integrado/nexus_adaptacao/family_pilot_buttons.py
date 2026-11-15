"""Pure, opt-in interactive WhatsApp buttons for the fictional NEXUS pilot.

No network, database, patient identifiers, or AI calls. Button IDs are tied
explicitly to their questionnaire stage so older buttons cannot silently
answer a different question. Slot lists and confirmation use persisted, opaque IDs;
activation still requires separate operational and UX approval. This module never sends invitation templates.
"""
from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from zoneinfo import ZoneInfo
import json
import re

from .channel_presentation import MenuChoice, plan_interactive_menu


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


# Slot payloads are separate from human-readable reply_text. No metadata is
# serialized into visible text, even when the interactive feature is disabled.
_SLOT_ID = re.compile(r"NXS1\.[0-9a-f]{64}\Z")
_VISIBLE_TOKEN = re.compile(r"NXS1\.[0-9a-f]{64}|[A-F0-9]{32}-[1-9][0-9]*")


def _visible(text, limit):
    if (type(text) is not str or not text.strip() or len(text) > limit
            or _VISIBLE_TOKEN.search(text)):
        raise ValueError("Invalid visible slot text")


def validate_slot_payload(payload: dict) -> None:
    """Strict allowlisted transport shape; no destination or hidden fallback."""
    if type(payload) is not dict or set(payload) != {"type", "interactive"} or payload["type"] != "interactive":
        raise ValueError("Invalid persisted slot payload")
    obj = payload["interactive"]
    if type(obj) is not dict or set(obj) != {"type", "body", "action"}:
        raise ValueError("Invalid slot interaction")
    if type(obj["body"]) is not dict or set(obj["body"]) != {"text"}:
        raise ValueError("Invalid slot body")
    _visible(obj["body"]["text"], 1024)
    action = obj["action"]
    if type(action) is not dict:
        raise ValueError("Invalid slot action")
    if obj["type"] == "button":
        if set(action) != {"buttons"} or type(action["buttons"]) is not list or not 1 <= len(action["buttons"]) <= 3:
            raise ValueError("Invalid slot buttons")
        choices = []
        for button in action["buttons"]:
            if type(button) is not dict or set(button) != {"type", "reply"} or button["type"] != "reply":
                raise ValueError("Invalid slot button")
            reply = button["reply"]
            if type(reply) is not dict or set(reply) != {"id", "title"}:
                raise ValueError("Invalid slot button reply")
            _visible(reply["title"], 20)
            choices.append(reply)
    elif obj["type"] == "list":
        if set(action) != {"button", "sections"}:
            raise ValueError("Invalid slot list")
        _visible(action["button"], 20)
        sections = action["sections"]
        if type(sections) is not list or len(sections) != 1 or type(sections[0]) is not dict or set(sections[0]) != {"title", "rows"}:
            raise ValueError("Invalid slot sections")
        _visible(sections[0]["title"], 24)
        choices = sections[0]["rows"]
        if type(choices) is not list or not 1 <= len(choices) <= 10:
            raise ValueError("Invalid slot rows")
        for row in choices:
            if type(row) is not dict or set(row) != {"id", "title"}:
                raise ValueError("Invalid slot row")
            _visible(row["title"], 24)
    else:
        raise ValueError("Unsupported slot interaction")
    ids = [x["id"] for x in choices]
    if any(type(x) is not str or not _SLOT_ID.fullmatch(x) for x in ids) or len(set(ids)) != len(ids):
        raise ValueError("Invalid or duplicate slot IDs")
    if len(json.dumps(payload, ensure_ascii=True, allow_nan=False)) > 4096:
        raise ValueError("Slot payload too large")


def format_slot_label(label: str) -> str:
    """Patient-facing time in Brasilia; IDs and persisted offer stay exact."""
    value=label.removesuffix(" - fictício")
    try:
        instant=datetime.fromisoformat(value)
    except ValueError:
        if 1<=len(value)<=24:return value
        raise ValueError("Título de horário inválido") from None
    offset=instant.utcoffset()
    if offset is None or instant.microsecond or offset.total_seconds()%60:
        raise ValueError("Título de horário inválido")
    local=instant.astimezone(ZoneInfo('America/Sao_Paulo'))
    return local.strftime('%d/%m às %H:%M:%S' if local.second else '%d/%m às %H:%M')


def _slot_title(label: str) -> str:
    compact=format_slot_label(label)
    if not 1<=len(compact)<=24:raise ValueError("Título de horário inválido")
    return compact


def build_slot_menu(body: str, options: tuple[tuple[str, str], ...]) -> dict:
    """Adapt the existing menu planner; no second scheduling engine."""
    # Persisted labels stay exact; only the interactive title is compacted.
    choices = tuple(MenuChoice(identity, _slot_title(label))
                    for identity, label in options)
    plan = plan_interactive_menu(body, choices)
    if plan["kind"] == "button":
        action = {"buttons": [{"type": "reply", "reply": x} for x in plan["buttons"]]}
    else:
        action = {"button": "Ver horarios", "sections": plan["sections"]}
    result = {"type": "interactive", "interactive": {
        "type": plan["kind"], "body": {"text": body}, "action": action}}
    validate_slot_payload(result)
    return result


def build_slot_confirmation(body: str, confirm_id: str, back_id: str) -> dict:
    result = {"type": "interactive", "interactive": {"type": "button",
        "body": {"text": body}, "action": {"buttons": [
            {"type": "reply", "reply": {"id": confirm_id, "title": "Confirmar"}},
            {"type": "reply", "reply": {"id": back_id, "title": "Voltar"}},
        ]}}}
    validate_slot_payload(result)
    return result


def validate_prepared_payload(payload, *, home_menu_enabled=False):
    from .nia_home_menu import is_home_payload,validate_home_menu
    if type(home_menu_enabled) is not bool:
        raise ValueError('Explicit home menu mode required')
    if is_home_payload(payload):
        if not home_menu_enabled:
            raise PermissionError('Home menu is not enabled')
        validate_home_menu(payload)
    else:
        validate_slot_payload(payload)


def build_prepared_reply_payload(to: str, reply: str, slot_payload=None, *, interactive=False,
                                 home_menu_enabled=False) -> dict:
    """Validate before claim. Disabled/invalid interactive slots NEVER fallback."""
    if type(slot_payload) is dict and slot_payload.get('type')=='nexus_briefing_prepared_v1':
        raise PermissionError('Prepared briefing delivery requires separate authorization')
    if slot_payload is None:
        # Fail closed for old unapproved code-copy offers or serialized data.
        if type(reply) is not str or _VISIBLE_TOKEN.search(reply) or reply.lstrip().startswith(("{", "[")):
            raise ValueError("Unsafe legacy reply")
        return build_reply_payload(to, reply, interactive=interactive)
    if not interactive:
        raise PermissionError("Interactive slot delivery is not enabled")
    validate_prepared_payload(slot_payload,home_menu_enabled=home_menu_enabled)
    if reply != slot_payload["interactive"]["body"]["text"]:
        raise ValueError("Reply text and payload disagree")
    if type(to) is not str or not to:
        raise ValueError("Invalid slot recipient")
    return {"messaging_product": "whatsapp", "recipient_type": "individual", "to": to,
            **slot_payload}

