"""Strict, transport-free WhatsApp interactive menu planner for NEXUS.

This only builds a draft contract; it does not send messages, reserve slots,
confirm appointments or replace the protected second-click booking flow.
Live provider limits and permissions must be rechecked during integration.
"""
from __future__ import annotations

from dataclasses import dataclass
import re

_ID = re.compile(r"^[a-zA-Z0-9_.:-]{1,160}$")
MAX_OPTIONS = 200
PAGE_SIZE = 8


@dataclass(frozen=True)
class MenuChoice:
    id: str
    title: str

    def __post_init__(self):
        if not isinstance(self.id, str) or not _ID.fullmatch(self.id) or self.id.startswith("nexus.nav."):
            raise ValueError("ID de opção inválido")
        if not isinstance(self.title, str) or not self.title.strip() or len(self.title) > 24 or "\n" in self.title:
            raise ValueError("Título de opção inválido")


def plan_interactive_menu(question: str, choices: tuple[MenuChoice, ...], *, page: int = 0) -> dict:
    """Use up to 3 buttons (20 chars), otherwise paginated lists of <=10 rows.

    Navigation is not a booking choice; a response with navigation_id must only
    cause another *freshly validated* menu, not change agenda state.
    """
    if not isinstance(question, str) or not question.strip() or len(question) > 1024:
        raise ValueError("Pergunta inválida")
    if not isinstance(choices, tuple) or not 1 <= len(choices) <= MAX_OPTIONS:
        raise ValueError("Opções inválidas")
    if any(not isinstance(c, MenuChoice) for c in choices):
        raise ValueError("Opção incorreta")
    if len({c.id for c in choices}) != len(choices):
        raise ValueError("IDs repetidos")
    if type(page) is not int or page < 0:
        raise ValueError("Página inválida")
    if len(choices) <= 3:
        if page != 0 or any(len(c.title) > 20 for c in choices):
            if page != 0:
                raise ValueError("Página inválida")
        else:
            return {"kind": "button", "body": question,
                    "buttons": [{"id": c.id, "title": c.title} for c in choices],
                    "choice_ids": [c.id for c in choices], "does_not_confirm": True,
                    "send_performed": False, "booking_performed": False}
    pages = (len(choices) + PAGE_SIZE - 1) // PAGE_SIZE
    if page >= pages:
        raise ValueError("Página inexistente")
    selection = choices[page * PAGE_SIZE:(page + 1) * PAGE_SIZE]
    reserved = {c.id for c in choices}
    # Reserved IDs cannot shadow true patient/provider choices.
    nav_back, nav_next = f"nexus.nav.back.{page}", f"nexus.nav.next.{page}"
    if nav_back in reserved or nav_next in reserved:
        raise ValueError("ID reservado")
    rows = [{"id": c.id, "title": c.title} for c in selection]
    if page > 0:
        rows.append({"id": nav_back, "title": "Página anterior"})
    if page + 1 < pages:
        rows.append({"id": nav_next, "title": "Próximas opções"})
    return {"kind": "list", "body": question, "button": "Ver opções",
            "sections": [{"title": "Opções disponíveis", "rows": rows}],
            "choice_ids": [c.id for c in selection],
            "navigation_ids": {"previous": nav_back if page > 0 else None,
                               "next": nav_next if page + 1 < pages else None},
            "page": page, "total_pages": pages, "does_not_confirm": True,
            "send_performed": False, "booking_performed": False}


def validate_menu_reply(menu: dict, reply_id: str) -> dict:
    """Never treat navigation or initial selection as confirmed booking intent."""
    if not isinstance(menu, dict) or not isinstance(reply_id, str):
        raise ValueError("Resposta inválida")
    if reply_id in menu.get("choice_ids", []):
        return {"action": "select_only", "choice_id": reply_id, "requires_second_click": True}
    navigation = menu.get("navigation_ids", {})
    if reply_id == navigation.get("next") and navigation.get("next") is not None:
        return {"action": "refresh_menu", "page": menu["page"] + 1}
    if reply_id == navigation.get("previous") and navigation.get("previous") is not None:
        return {"action": "refresh_menu", "page": menu["page"] - 1}
    raise ValueError("Resposta fora do menu atual")
