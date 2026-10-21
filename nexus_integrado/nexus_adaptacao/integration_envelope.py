"""Transport boundary: authenticates raw Meta-like webhook bytes BEFORE JSON parse.

Does not perform live API calls, persist events, or interpret medical/booking
messages. Provider/app wiring and exactly-once handling remain external gates.
"""
from __future__ import annotations
import hashlib
import hmac
import json
import re

_PH = re.compile(r"^[0-9]{5,40}$")
_SIGN = re.compile(r"^sha256=[0-9a-fA-F]{64}$")


def inspect_signed_webhook(raw: bytes, signature: str, *, app_secret: bytes,
                           clinic_phone_ids: dict[str, str]) -> dict:
    """Return only a validated clinic route and content count (never identifiers)."""
    if not isinstance(raw, bytes) or not 0 < len(raw) <= 256_000:
        raise ValueError("Webhook inválido")
    if not isinstance(app_secret, bytes) or len(app_secret) < 32:
        raise ValueError("Chave inadequada")
    if not isinstance(signature, str) or not _SIGN.fullmatch(signature):
        raise PermissionError("Assinatura ausente")
    expected = "sha256=" + hmac.new(app_secret, raw, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected.lower(), signature.lower()):
        raise PermissionError("Assinatura incorreta")
    if not isinstance(clinic_phone_ids, dict) or not clinic_phone_ids:
        raise ValueError("Rotas não configuradas")
    if len(set(clinic_phone_ids.values())) != len(clinic_phone_ids):
        raise ValueError("Telefone associado a mais de uma clínica")
    if any(not isinstance(k, str) or not k or not isinstance(v, str) or not _PH.fullmatch(v)
           for k, v in clinic_phone_ids.items()):
        raise ValueError("Rota inválida")
    try:
        payload = json.loads(raw)
        if type(payload) is not dict or payload.get("object") != "whatsapp_business_account":
            raise ValueError("Objeto inesperado")
        entries = payload["entry"]
        if type(entries) is not list or not 1 <= len(entries) <= 100:
            raise ValueError("Entradas inválidas")
        matched = set()
        total = 0
        for entry in entries:
            changes = entry["changes"]
            if type(changes) is not list or not 1 <= len(changes) <= 100:
                raise ValueError("Alterações inválidas")
            for change in changes:
                if change["field"] != "messages":
                    raise ValueError("Evento inesperado")
                data = change["value"]
                if data["messaging_product"] != "whatsapp":
                    raise ValueError("Plataforma inesperada")
                phone = data["metadata"]["phone_number_id"]
                if phone not in clinic_phone_ids.values():
                    raise PermissionError("Canal não vinculado")
                matched.add(next(c for c, p in clinic_phone_ids.items() if p == phone))
                msgs = data.get("messages", [])
                stats = data.get("statuses", [])
                if type(msgs) is not list or type(stats) is not list:
                    raise ValueError("Mensagens inválidas")
                total += len(msgs) + len(stats)
                if total > 1000:
                    raise ValueError("Lote grande demais")
        if len(matched) != 1:
            raise PermissionError("Lote entre clínicas não permitido")
        return {"clinic_id": next(iter(matched)), "item_count": total,
                "signature_verified": True, "payload_not_acted_on": True,
                "outbound_calls": 0, "contains_patient_identifiers": False}
    except (KeyError, TypeError, IndexError, AttributeError, UnicodeDecodeError,
            json.JSONDecodeError) as exc:
        raise ValueError("Corpo assinado malformado") from exc
