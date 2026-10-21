"""Offline signed interactive menu receipts for the NEXUS scheduling sandbox.

This is a server-side HMAC context, NOT a WhatsApp payload, proof of delivery,
identity provider, one-time replay defense, or booking confirmation. Caller must
supply a genuine menu it generated and keep the signing key private.
"""
from __future__ import annotations

import base64
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import json
import re
import secrets

from .channel_presentation import validate_menu_reply

_IDENTIFIER = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")
_CHOICE_ID = re.compile(r"^[A-Za-z0-9_.:-]{1,160}$")
_TOKEN_PATTERN = re.compile(r"^[A-Za-z0-9_-]+\.[0-9a-f]{64}$")
_MAX_TOKEN_SIZE = 2048


def _aware(moment: datetime) -> bool:
    return (isinstance(moment, datetime) and moment.tzinfo is not None
            and moment.utcoffset() is not None)


def _key(secret: bytes) -> bytes:
    if not isinstance(secret, bytes) or len(secret) < 32:
        raise ValueError("Segredo HMAC insuficiente")
    return secret


def _identity(clinic_id: str, contact_reference: str, secret: bytes) -> str:
    if not isinstance(clinic_id, str) or not _IDENTIFIER.fullmatch(clinic_id):
        raise ValueError("Clínica inválida")
    if (not isinstance(contact_reference, str)
            or not 1 <= len(contact_reference) <= 256
            or not contact_reference.strip()):
        raise ValueError("Referência fictícia inválida")
    return hmac.new(secret, (clinic_id + "\0" + contact_reference).encode(),
                    hashlib.sha256).hexdigest()


def _fingerprint(menu: dict) -> str:
    """Fingerprint the exact choice set, page, navigation and question."""
    if not isinstance(menu, dict) or menu.get("kind") not in ("button", "list"):
        raise ValueError("Menu inválido")
    if (menu.get("does_not_confirm") is not True
            or menu.get("send_performed") is not False
            or menu.get("booking_performed") is not False):
        raise ValueError("Menu não é uma seleção segura")
    ids = menu.get("choice_ids")
    if (not isinstance(ids, list) or not 1 <= len(ids) <= 8
            or any(not isinstance(x, str) or not _CHOICE_ID.fullmatch(x)
                   for x in ids)
            or len(ids) != len(set(ids))):
        raise ValueError("Escolhas inválidas")
    nav = menu.get("navigation_ids", {})
    if menu["kind"] == "button":
        if nav or "page" in menu or len(ids) > 3:
            raise ValueError("Botões inválidos")
        buttons = menu.get("buttons")
        if (not isinstance(buttons, list) or len(buttons) != len(ids)
                or any(not isinstance(b, dict) or not isinstance(b.get("id"), str)
                       or not isinstance(b.get("title"), str) for b in buttons)
                or [b["id"] for b in buttons] != ids):
            raise ValueError("Botões e escolhas inconsistentes")
    else:
        if type(menu.get("page")) is not int or menu["page"] < 0:
            raise ValueError("Página inválida")
        if not isinstance(nav, dict) or set(nav) != {"previous", "next"}:
            raise ValueError("Navegação inválida")
        for value in nav.values():
            if value is not None and (not isinstance(value, str)
                                      or not _IDENTIFIER.fullmatch(value)
                                      or value in ids):
                raise ValueError("Navegação conflitante")
        rows = menu.get("sections")
        if (not isinstance(rows, list) or len(rows) != 1
                or not isinstance(rows[0], dict)
                or not isinstance(rows[0].get("rows"), list)):
            raise ValueError("Linhas inválidas")
        if any(not isinstance(r, dict) or not isinstance(r.get("id"), str)
               or not isinstance(r.get("title"), str) for r in rows[0]["rows"]):
            raise ValueError("Linhas inválidas")
        visible = [r["id"] for r in rows[0]["rows"]]
        expected_visible = set(ids) | {x for x in nav.values() if x is not None}
        if (len(visible) != len(expected_visible) or set(visible) != expected_visible):
            raise ValueError("Linhas inconsistentes com escolhas")
    body = menu.get("body")
    if not isinstance(body, str) or not body.strip() or len(body) > 1024:
        raise ValueError("Pergunta inválida")
    # Sign all visible text and metadata, not just IDs: a changed label could
    # otherwise misrepresent which time or day the patient selected.
    try:
        raw = json.dumps(menu, sort_keys=True, separators=(",", ":"),
                         ensure_ascii=True, allow_nan=False).encode()
    except (TypeError, ValueError) as exc:
        raise ValueError("Menu não serializável") from exc
    if len(raw) > 8192:
        raise ValueError("Menu excessivamente grande")
    return hashlib.sha256(raw).hexdigest()


def seal_menu_context(menu: dict, *, clinic_id: str, contact_reference: str,
                      issued_at: datetime, secret: bytes,
                      lifetime_seconds: int = 180) -> str:
    """Sign a single menu generation for an authorized demo contact."""
    secret = _key(secret)
    if not _aware(issued_at) or type(lifetime_seconds) is not int or not 1 <= lifetime_seconds <= 300:
        raise ValueError("Relógio ou validade inválidos")
    payload = {
        "v": 2, "clinic": clinic_id,
        "nonce": secrets.token_hex(16),
        "contact": _identity(clinic_id, contact_reference, secret),
        "menu": _fingerprint(menu),
        "issued": issued_at.astimezone(timezone.utc).isoformat(),
        "expires": (issued_at + timedelta(seconds=lifetime_seconds)).astimezone(timezone.utc).isoformat(),
    }
    encoded = base64.urlsafe_b64encode(json.dumps(
        payload, sort_keys=True, separators=(",", ":")).encode()).rstrip(b"=").decode()
    signature = hmac.new(secret, encoded.encode(), hashlib.sha256).hexdigest()
    return encoded + "." + signature


def _unique_token_fields(pairs: list[tuple[str, object]]) -> dict:
    """Reject duplicate signed JSON claims even with a matching HMAC."""
    result = {}
    for name, value in pairs:
        if name in result:
            raise ValueError("Campo repetido em enquete assinada")
        result[name] = value
    return result


def _reject_nonfinite_token_number(value: str):
    raise ValueError("Número não finito em enquete assinada")


def validate_menu_context(token: str, menu: dict, reply_id: str, *,
                          clinic_id: str, contact_reference: str,
                          now: datetime, secret: bytes) -> dict:
    """Validate a displayed-page reply. Result NEVER books or sends anything."""
    secret = _key(secret)
    if not isinstance(token, str) or len(token) > _MAX_TOKEN_SIZE or not _TOKEN_PATTERN.fullmatch(token):
        raise ValueError("Token de enquete inválido")
    if not _aware(now):
        raise ValueError("Relógio inválido")
    encoded, signature = token.rsplit(".", 1)
    expected = hmac.new(secret, encoded.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(signature, expected):
        raise PermissionError("Enquete adulterada")
    try:
        decoded = base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4))
        data = json.loads(decoded, object_pairs_hook=_unique_token_fields,
                          parse_constant=_reject_nonfinite_token_number)
        if (type(data) is not dict
                or set(data) != {"v", "clinic", "contact", "menu", "issued", "expires", "nonce"}
                or type(data["v"]) is not int or data["v"] != 2
                or not isinstance(data["nonce"], str)
                or not re.fullmatch(r"[0-9a-f]{32}", data["nonce"])):
            raise ValueError("Formato inválido")
        if (data["clinic"] != clinic_id or not isinstance(data["contact"], str)
                or not hmac.compare_digest(data["contact"],
                    _identity(clinic_id, contact_reference, secret))):
            raise PermissionError("Clínica ou contato incompatível")
        issued = datetime.fromisoformat(data["issued"])
        expires = datetime.fromisoformat(data["expires"])
        if (not _aware(issued) or not _aware(expires)
                or now.astimezone(timezone.utc) < issued.astimezone(timezone.utc)
                or now.astimezone(timezone.utc) >= expires.astimezone(timezone.utc)
                or not timedelta(0) < expires - issued <= timedelta(minutes=5)):
            raise ValueError("Enquete vencida")
        if not isinstance(data["menu"], str) or not hmac.compare_digest(data["menu"], _fingerprint(menu)):
            raise PermissionError("Menu diferente do assinado")
    except (UnicodeDecodeError, ValueError, TypeError, KeyError, OverflowError) as exc:
        raise ValueError("Token de enquete inválido") from exc
    action = validate_menu_reply(menu, reply_id)
    return {
        "action": action["action"],
        "choice_id": action.get("choice_id"),
        "page": action.get("page"),
        "requires_second_click": action.get("requires_second_click", False),
        "contact_bound": True,
        "clinic_bound": True,
        "message_sent_here": False,
        "booking_confirmed": False,
        "external_provider_verified_here": False,
        "single_use_guaranteed": False,
    }
