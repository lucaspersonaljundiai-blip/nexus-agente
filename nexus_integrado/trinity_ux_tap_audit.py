"""Offline UX audit of the NEXUS fictional WhatsApp slot-selection flow.

This module inspects *already constructed* interactive payloads; it neither
creates booking tokens nor checks security, consent, delivery or availability.
It does not choose product policy or a timeout for the pilot.
"""
from __future__ import annotations

from dataclasses import dataclass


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
        if type(reply) is not dict or not isinstance(reply.get("id"), str) or not reply["id"]:
            raise ValueError("Missing reply identity")
        result.append(reply)
    if len({item["id"] for item in result}) != len(result):
        raise ValueError("Duplicate reply identities")
    return result


def audit_slot_flow(offer: dict, confirmation: dict, *, navigation_taps: int = 0) -> TapAudit:
    """Estimate ideal minimum taps: buttons=1, list=open+select, confirm=1.

    ``navigation_taps`` represents additional physical touches taken to reach
    another list page. The tool *never* claims that a two-decision sequence is
    a literal two-touch sequence, or that an E2E booking was executed.
    """
    if type(navigation_taps) is not int or navigation_taps < 0:
        raise ValueError("Invalid additional navigation taps")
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
        action = menu["action"]
        if not isinstance(action.get("button"), str) or not action["button"]:
            raise ValueError("List requires a visible open-menu button")
        sections = action.get("sections")
        if type(sections) is not list or len(sections) != 1 or type(sections[0]) is not dict:
            raise ValueError("Invalid list sections")
        choices = sections[0].get("rows")
        if type(choices) is not list or not 1 <= len(choices) <= 10:
            raise ValueError("List must have 1-10 rows")
        if any(type(row) is not dict or not isinstance(row.get("id"), str) or not row["id"] for row in choices):
            raise ValueError("Invalid list row")
        if len({row["id"] for row in choices}) != len(choices):
            raise ValueError("Duplicate list row identities")
        taps_for_offer = 2
    count = taps_for_offer + 1 + navigation_taps
    return TapAudit(menu["type"], len(choices), count, 2, count <= 2, True)
