"""Offline, synthetic UX audit of NEXUS WhatsApp slot-selection interactions.

Inspects already-built interactive payloads only. It does not produce, send,
authenticate or authorize bookings, and cannot measure real device behavior.
Product must separately approve a two-decision vs two-touch rule and TTL.
"""
from __future__ import annotations

from dataclasses import dataclass
import re

_NAV_ID = re.compile(r"nexus\.nav\.(?:back|next)\.(0|[1-9][0-9]*)\Z")


@dataclass(frozen=True)
class TapAudit:
    offer_kind: str
    displayed_options: int
    minimum_physical_taps: int
    patient_decisions: int
    meets_literal_two_taps: bool
    meets_two_decisions: bool


def _interactive(payload: dict) -> dict:
    if type(payload) is not dict or payload.get("type") != "interactive":
        raise ValueError("Expected an interactive WhatsApp payload")
    obj = payload.get("interactive")
    if type(obj) is not dict or obj.get("type") not in ("button", "list"):
        raise ValueError("Unsupported interactive WhatsApp shape")
    # Reject obviously unsendable UX fixtures. This is intentionally a
    # minimal presentation check, not a replacement for transport validation.
    body = obj.get("body")
    if (type(body) is not dict or type(body.get("text")) is not str
            or not body["text"].strip() or len(body["text"]) > 1024):
        raise ValueError("Invalid visible interactive body")
    if type(obj.get("action")) is not dict:
        raise ValueError("Missing interactive action")
    return obj


def _replies(buttons: object) -> list[dict]:
    if type(buttons) is not list or not 1 <= len(buttons) <= 3:
        raise ValueError("Expected 1-3 reply buttons")
    result = []
    for item in buttons:
        if type(item) is not dict or item.get("type") != "reply":
            raise ValueError("Invalid reply button")
        reply = item.get("reply")
        if type(reply) is not dict or type(reply.get("id")) is not str or not reply["id"]:
            raise ValueError("Missing reply identity")
        if (type(reply.get("title")) is not str or not reply["title"].strip()
                or len(reply["title"]) > 20):
            raise ValueError("Invalid visible reply title")
        result.append(reply)
    if len({item["id"] for item in result}) != len(result):
        raise ValueError("Duplicate reply identities")
    return result


def _list_choices(action: dict) -> tuple[list[dict], int]:
    if (type(action.get("button")) is not str or not action["button"].strip()
            or len(action["button"]) > 20):
        raise ValueError("List requires a visible open-menu button")
    sections = action.get("sections")
    if type(sections) is not list or len(sections) != 1 or type(sections[0]) is not dict:
        raise ValueError("Invalid list sections")
    title = sections[0].get("title")
    if type(title) is not str or not title.strip() or len(title) > 24:
        raise ValueError("Invalid visible list section title")
    rows = sections[0].get("rows")
    if type(rows) is not list or not 1 <= len(rows) <= 10:
        raise ValueError("List must have 1-10 rows")
    if any(type(row) is not dict or type(row.get("id")) is not str or not row["id"]
           or type(row.get("title")) is not str or not row["title"].strip()
           or len(row["title"]) > 24 for row in rows):
        raise ValueError("Invalid visible list row")
    if len({row["id"] for row in rows}) != len(rows):
        raise ValueError("Duplicate list row identities")
    choices: list[dict] = []
    navigation_pages: set[int] = set()
    previous_page = None
    for row in rows:
        identity = row["id"]
        if identity.startswith("nexus.nav."):
            match = _NAV_ID.fullmatch(identity)
            if not match:
                raise ValueError("Unknown navigation identity")
            page = int(match.group(1))
            navigation_pages.add(page)
            if identity.startswith("nexus.nav.back."):
                previous_page = page
        else:
            choices.append(row)
    if not choices:
        raise ValueError("No bookable options on menu")
    if len(navigation_pages) > 1:
        raise ValueError("Inconsistent navigation page IDs")
    return choices, (previous_page if previous_page is not None else 0)


def audit_slot_flow(offer: dict, confirmation: dict, *, navigation_steps: int = 0) -> TapAudit:
    """Estimate minimum touches for a specific route, not a real UI observation.

    Button selection = one touch; list = open + select = two touches;
    confirmation = one touch. Each additional *list navigation step* itself
    requires two touches (open list + choose navigation row). The list-page
    back ID, if present, gives a minimum route distance from initial page 0.
    Navigation is not a booking decision and does not count as a slot.
    """
    if type(navigation_steps) is not int or navigation_steps < 0:
        raise ValueError("Invalid list navigation steps")
    menu = _interactive(offer)
    confirm = _interactive(confirmation)
    if confirm["type"] != "button":
        raise ValueError("Confirmation must be an explicit reply button")
    confirm_buttons = _replies(confirm["action"].get("buttons"))
    if not any(x.get("title") == "Confirmar" for x in confirm_buttons):
        raise ValueError("No explicit Confirmar action")
    if menu["type"] == "button":
        choices = _replies(menu["action"].get("buttons"))
        taps_for_offer = 1
    else:
        choices, minimum_steps = _list_choices(menu["action"])
        if navigation_steps < minimum_steps:
            raise ValueError("Navigation steps understate displayed list page")
        taps_for_offer = 2
    count = taps_for_offer + 1 + 2 * navigation_steps
    return TapAudit(menu["type"], len(choices), count, 2, count <= 2, True)
