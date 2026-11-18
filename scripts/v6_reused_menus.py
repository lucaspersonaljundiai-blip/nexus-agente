"""Reuse the already implemented NIA / WhatsApp menu planner for V6 TEST.

This module does NOT create a second menu engine. It reuses NIA home menu,
channel_presentation and slot time formatting from previous NEXUS versions.
Only the opaque choice identity is V6-specific. No network, provider calls,
DB connections, consent issuance or automatic confirmation occur here.
The trusted private host must persist the offer and check expiry/ownership
from PostgreSQL before accepting either click or sending a payload.
"""
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import hmac
import re
from zoneinfo import ZoneInfo

from nexus_integrado.nexus_adaptacao import nia_home_menu
from nexus_integrado.nexus_adaptacao.channel_presentation import (
    MenuChoice, plan_interactive_menu, validate_menu_reply,
)
from nexus_integrado.nexus_adaptacao.family_pilot_buttons import format_slot_label
from .v8_solo_medical_approval import is_v8_run

_RUN = re.compile(r"nia-v6-[a-z0-9][a-z0-9-]{4,80}\Z")
_REF = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}\Z")
_DIGEST = re.compile(r"[0-9a-f]{64}\Z")


@dataclass(frozen=True)
class V6Offer:
    run_id: str
    clinic_id: str
    sender_digest: str
    offer_ref: str
    expires_at: datetime
    options: tuple[tuple[str, str], ...]


def _valid(offer, digest_key):
    if (type(offer) is not V6Offer or type(digest_key) is not bytes
            or len(digest_key) < 32 or type(offer.run_id) is not str
            or not _RUN.fullmatch(offer.run_id)
            or type(offer.clinic_id) is not str
            or not _REF.fullmatch(offer.clinic_id)
            or type(offer.sender_digest) is not str
            or not _DIGEST.fullmatch(offer.sender_digest)
            or type(offer.offer_ref) is not str
            or not _REF.fullmatch(offer.offer_ref)
            or type(offer.expires_at) is not datetime
            or offer.expires_at.tzinfo is None
            or offer.expires_at.utcoffset() is None
            or type(offer.options) is not tuple
            or not 1 <= len(offer.options) <= 8):
        raise ValueError("Trusted V6 offer required")
    seen = set()
    for pair in offer.options:
        if (type(pair) is not tuple or len(pair) != 2 or
                type(pair[0]) is not str or not _REF.fullmatch(pair[0])
                or type(pair[1]) is not str or not pair[1]):
            raise ValueError("Invalid V6 slot mapping")
        if pair[0] in seen:
            raise ValueError("Duplicated V6 slot")
        seen.add(pair[0])


def _choice_id(offer, slot_id, digest_key):
    # Only the V6 namespace differs from the historic NXS1 pattern.
    data = ("v6_offer_choice\0" + "\0".join((
        offer.run_id, offer.clinic_id, offer.sender_digest,
        offer.offer_ref, slot_id, offer_expiry_token_value(offer),
    ))).encode("utf-8")
    return "NXS6." + hmac.new(digest_key, data, hashlib.sha256).hexdigest()


def offer_expiry_token_value(offer):
    expiry = offer.expires_at
    if is_v8_run(offer.run_id):
        expiry = expiry.astimezone(timezone.utc)
    return expiry.isoformat()


def build_v6_slot_menu(offer: V6Offer, *, digest_key: bytes,
                       body="Escolha um horário de teste. Nada foi confirmado."):
    """Build the existing NEXUS interactive layout, without sending it."""
    _valid(offer, digest_key)
    if is_v8_run(offer.run_id):
        return _build_day_sections(offer, digest_key)
    choices = tuple(MenuChoice(_choice_id(offer, slot, digest_key),
                                format_slot_label(label))
                    for slot, label in offer.options)
    return plan_interactive_menu(body, choices)


def _build_day_sections(offer, digest_key):
    brasilia = ZoneInfo('America/Sao_Paulo')
    slots = []
    for slot, stamp in offer.options:
        start = datetime.fromisoformat(stamp)
        if start.utcoffset() is None or start.second or start.microsecond:
            raise ValueError('A data e o minuto do horário são obrigatórios')
        slots.append((start.astimezone(brasilia), slot))
    by_day = {}
    for start, slot in sorted(slots):
        rows = by_day.setdefault(start.strftime('%d/%m/%Y'), [])
        rows.append({'id': _choice_id(offer, slot, digest_key),
                     'title': start.strftime('%H:%M')})
    sections = [{'title': day, 'rows': rows} for day, rows in by_day.items()]
    blocks = ['\n'.join([day, *(r['title'] for r in rows)]) for day, rows in by_day.items()]
    return {'kind': 'list', 'body': 'Horários livres (Brasília)\n\n' + '\n\n'.join(blocks),
            'button': 'Escolher horário', 'sections': sections,
            'choice_ids': [row['id'] for rows in by_day.values() for row in rows],
            'does_not_confirm': True, 'send_performed': False, 'booking_performed': False}


def resolve_v6_slot_choice(offer: V6Offer, choice_id: str, *,
                           digest_key: bytes, now: datetime):
    """Return slot only after matching a current persisted offer.

    The caller MUST load this offer from private PostgreSQL using verified
    clinic and sender digests. This function never treats first click as
    authorization to create a Google event.
    """
    _valid(offer, digest_key)
    if (type(now) is not datetime or now.tzinfo is None
            or now.utcoffset() is None or
            not now < offer.expires_at):
        raise ValueError("V6 offer expired")
    if type(choice_id) is not str:
        raise ValueError("V6 selection invalid")
    plan = build_v6_slot_menu(offer, digest_key=digest_key)
    result = validate_menu_reply(plan, choice_id)
    if result.get("action") != "select_only":
        raise ValueError("V6 selection must be confirmed separately")
    for slot_id, _ in offer.options:
        if hmac.compare_digest(choice_id, _choice_id(offer, slot_id, digest_key)):
            return slot_id
    raise ValueError("V6 choice mismatch")


def existing_nia_home_menu():
    """Reuse the approved original NIA home copy and actions unchanged."""
    return nia_home_menu.build_home_menu()
