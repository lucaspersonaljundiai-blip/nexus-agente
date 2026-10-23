"""Meta WhatsApp webhook subscription handshake - pure GET boundary.

This implements the documented GET hub.mode=subscribe, hub.verify_token and
hub.challenge verification handshake. Deploying an HTTPS callback, choosing
the verification token securely, adding an official Meta app subscription,
validating POST HMAC signatures and processing replies are SEPARATE steps.

No HTTP server is created here. No message is received/sent and no OAuth or
business account is connected by calling this function.
"""
from __future__ import annotations

import hmac
import re
from urllib.parse import parse_qsl

_ALLOWED = frozenset({"hub.mode", "hub.verify_token", "hub.challenge"})
# Meta may send both documented dotted names and legacy underscore aliases.
# Require all aliases to agree exactly to avoid parameter pollution.
_ALIASES = {"hub_mode": "hub.mode",
            "hub_verify_token": "hub.verify_token",
            "hub_challenge": "hub.challenge"}
_ALLOWED_WITH_ALIASES = _ALLOWED | frozenset(_ALIASES)
_CHALLENGE = re.compile(r"[0-9]{1,128}\Z")

_HEX = frozenset("0123456789abcdefABCDEF")


def _validate_raw_query_fields(raw_query: str) -> None:
    """Require canonical literal hub keys and valid percent-encoded values.

    Lenient decoders may accept malformed escapes or ignore an empty field,
    while an upstream proxy could interpret the same query differently.
    """
    if "#" in raw_query or any(ord(char) < 33 or ord(char) > 126
                               for char in raw_query):
        raise ValueError("Consulta de verificação malformada")
    parts = raw_query.split("&")
    if len(parts) not in (3, 6):
        raise ValueError("Número incorreto de parâmetros")
    raw_keys = []
    for part in parts:
        name, separator, value = part.partition("=")
        if separator != "=" or name not in _ALLOWED_WITH_ALIASES:
            raise ValueError("Nome de parâmetro ambíguo")
        raw_keys.append(name)
        for index, char in enumerate(value):
            if char == "%" and (index + 2 >= len(value)
                               or value[index + 1] not in _HEX
                               or value[index + 2] not in _HEX):
                raise ValueError("Escape de parâmetro inválido")
    expected = _ALLOWED if len(parts) == 3 else _ALLOWED_WITH_ALIASES
    if len(set(raw_keys)) != len(parts) or set(raw_keys) != expected:
        raise ValueError("Parâmetros duplicados ou ausentes")


def verify_meta_subscription_query(*, raw_query: str,
                                   configured_verify_token: str) -> dict:
    """Verify a provider GET challenge without logging or returning its token.

    The configured token MUST originate from a secret manager independent of
    this request. Reverse proxy must enforce HTTPS and fixed callback route.
    Reject unexpected/duplicate query fields before accepting the challenge.
    """
    if (type(configured_verify_token) is not str or
            not 32 <= len(configured_verify_token) <= 512 or
            any(ord(c) < 33 or ord(c) > 126
                for c in configured_verify_token)):
        raise ValueError("Token de verificação do servidor inválido")
    if (type(raw_query) is not str or not raw_query or
            len(raw_query) > 4096 or raw_query.startswith("?")):
        raise ValueError("Consulta de verificação inválida")
    _validate_raw_query_fields(raw_query)
    try:
        pairs = parse_qsl(raw_query, keep_blank_values=True,
                          strict_parsing=True, max_num_fields=6,
                          encoding="utf-8", errors="strict")
    except (ValueError, UnicodeError) as exc:
        raise ValueError("Consulta de verificação malformada") from None
    keys = [k for k, _ in pairs]
    allowed = _ALLOWED if len(keys) == 3 else _ALLOWED_WITH_ALIASES
    if len(keys) not in (3, 6) or set(keys) != allowed or len(keys) != len(set(keys)):
        raise ValueError("Parâmetros de verificação inesperados")
    fields = dict(pairs)
    if len(keys) == 6:
        for alias, canonical in _ALIASES.items():
            if fields[alias] != fields[canonical]:
                raise ValueError("Parâmetros de verificação conflitantes")
    if fields["hub.mode"] != "subscribe":
        raise PermissionError("Modo de verificação recusado")
    supplied = fields["hub.verify_token"]
    if (not isinstance(supplied, str) or
            not 1 <= len(supplied) <= 1024):
        raise PermissionError("Credencial de webhook recusada")
    if not hmac.compare_digest(
            supplied.encode("utf-8"),
            configured_verify_token.encode("utf-8")):
        raise PermissionError("Credencial de webhook recusada")
    challenge = fields["hub.challenge"]
    if not _CHALLENGE.fullmatch(challenge):
        raise ValueError("Desafio de assinatura inválido")
    return {
        "http_status": 200,
        "content_type": "text/plain; charset=utf-8",
        "body": challenge,
        "verification_only": True,
        "whatsapp_app_connected_by_this_function": False,
        "messages_sent": 0,
        "patient_data_processed": False,
    }
