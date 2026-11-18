"""Strict V6 -> official WhatsApp Cloud API interactive button payload.

The existing NIA menu planner is a DISPLAY CONTRACT, not a Meta API body.
Never submit its internal fields directly to Meta. This translator accepts
only exact HMAC-bound V6 reply identifiers, an explicitly allowlisted solo
recipient and up to three user-facing buttons. Larger paginated lists
intentionally fail closed pending separate navigation/ingress audit.

PURE: no sender, credentials, network, outbox, delivery ACK or booking.
A private outbox must durably claim this exact payload before any Meta POST.
"""
import json
import re
from datetime import datetime

_ID = re.compile(r"NXS6\.[0-9a-f]{64}\Z")
_PHONE = re.compile(r"[1-9][0-9]{9,14}\Z")


class V6MetaOutboundUnavailable(PermissionError):
    """No recipient, token or payload detail is exposed on failure."""


def build_v8_meta_slot_list(menu, *, recipient, allowed_recipient):
    """Validate the V8 test-only list, one section per Brasília date."""
    try:
        if (type(menu) is not dict or menu.get('kind') != 'list'
                or menu.get('does_not_confirm') is not True
                or menu.get('send_performed') is not False or menu.get('booking_performed') is not False
                or type(recipient) is not str or _PHONE.fullmatch(recipient) is None
                or recipient != allowed_recipient or menu.get('button') != 'Escolher horário'
                or type(menu.get('sections')) is not list or not 1 <= len(menu['sections']) <= 8):
            raise ValueError()
        tokens, dates, blocks = [], [], []
        for section in menu['sections']:
            if (type(section) is not dict or set(section) != {'title','rows'}
                    or type(section['title']) is not str
                    or not re.fullmatch(r'\d{2}/\d{2}/\d{4}', section['title'])
                    or type(section['rows']) is not list or not section['rows']):
                raise ValueError()
            dates.append(datetime.strptime(section['title'], '%d/%m/%Y'))
            times = []
            for row in section['rows']:
                if (type(row) is not dict or set(row) != {'id','title'}
                        or type(row['id']) is not str or not _ID.fullmatch(row['id'])
                        or type(row['title']) is not str
                        or not re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d', row['title'])):
                    raise ValueError()
                tokens.append(row['id'])
                times.append(row['title'])
            if times != sorted(set(times)):
                raise ValueError()
            blocks.append('\n'.join([section['title'], *times]))
        body = 'Horários livres (Brasília)\n\n' + '\n\n'.join(blocks)
        if (dates != sorted(set(dates)) or not 1 <= len(tokens) <= 8
                or len(set(tokens)) != len(tokens) or menu.get('choice_ids') != tokens
                or menu.get('body') != body):
            raise ValueError()
        return {'messaging_product': 'whatsapp', 'recipient_type': 'individual',
                'to': recipient, 'type': 'interactive', 'interactive': {
                    'type': 'list', 'body': {'text': body},
                    'action': {'button': menu['button'], 'sections': menu['sections']}}}
    except Exception:
        raise V6MetaOutboundUnavailable('V8 WhatsApp slot list unavailable') from None


def build_v6_meta_button_payload(menu, *, recipient, allowed_recipient):
    try:
        if (type(menu) is not dict
                or menu.get("kind") != "button"
                or menu.get("send_performed") is not False
                or menu.get("booking_performed") is not False
                or menu.get("does_not_confirm") is not True
                or type(recipient) is not str
                or _PHONE.fullmatch(recipient) is None
                or type(allowed_recipient) is not str
                or recipient != allowed_recipient
                or type(menu.get("body")) is not str
                or not 1 <= len(menu["body"]) <= 1024
                or any(ord(c) < 32 and c not in "\n\t" for c in menu["body"])
                or type(menu.get("buttons")) is not list
                or not 1 <= len(menu["buttons"]) <= 3):
            raise ValueError()
        buttons = menu["buttons"]
        tokens = []
        provider_buttons = []
        for choice in buttons:
            if (type(choice) is not dict
                    or set(choice) != {"id", "title"}
                    or type(choice["id"]) is not str
                    or _ID.fullmatch(choice["id"]) is None
                    or type(choice["title"]) is not str
                    or not 1 <= len(choice["title"]) <= 20
                    or any(ord(c) < 32 for c in choice["title"])):
                raise ValueError()
            tokens.append(choice["id"])
            provider_buttons.append({
                "type": "reply",
                "reply": {"id": choice["id"], "title": choice["title"]}})
        if (len(set(tokens)) != len(tokens)
                or menu.get("choice_ids") != tokens):
            raise ValueError()
        body = {
            "messaging_product": "whatsapp",
            "recipient_type": "individual",
            "to": recipient,
            "type": "interactive",
            "interactive": {
                "type": "button",
                "body": {"text": menu["body"]},
                "action": {"buttons": provider_buttons},
            },
        }
        # Strict bounded JSON; the actual private sender hashes the bytes
        # and claims a durable V6-specific attempt before network I/O.
        if len(json.dumps(body, ensure_ascii=True).encode("ascii")) > 8192:
            raise ValueError()
        return body
    except Exception:
        raise V6MetaOutboundUnavailable(
            "V6 WhatsApp interactive payload unavailable") from None
