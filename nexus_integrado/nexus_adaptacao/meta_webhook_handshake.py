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
_CHALLENGE = re.compile(r"[0-9]{1,128}\Z")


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
    try:
        pairs = parse_qsl(raw_query, keep_blank_values=True,
                          strict_parsing=True, max_num_fields=3,
                          encoding="utf-8", errors="strict")
    except (ValueError, UnicodeError) as exc:
        raise ValueError("Consulta de verificação malformada") from None
    keys = [k for k, _ in pairs]
    if len(keys) != 3 or set(keys) != _ALLOWED or len(keys) != len(set(keys)):
        raise ValueError("Parâmetros de verificação inesperados")
    fields = dict(pairs)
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
