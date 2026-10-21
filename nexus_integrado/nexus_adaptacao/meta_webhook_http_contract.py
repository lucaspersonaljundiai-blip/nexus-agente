"""OFFLINE Meta webhook HTTP contract; deny provider acknowledgement until queued.

No HTTP server, internet, WhatsApp Business credential, patient persistence,
outbound message or appointment. This component ONLY verifies the Meta GET
handshake or verifies a signed POST and refuses to ACK it. Production MUST
persist verified inbound data in a durable authenticated queue before sending
any HTTP 200 in response to POST. A signature alone is NOT durable delivery.

Trusted reverse proxy must guarantee HTTPS, path and source policy. The
is_https_attested flag is an INTERNAL attestation, not a client HTTP argument.
"""
from __future__ import annotations

from .integration_envelope import inspect_signed_webhook
from .meta_webhook_handshake import verify_meta_subscription_query

_META_PATH = "/integrations/meta/webhook"


def inspect_meta_http_contract(*, method: str, path: str,
                               is_https_attested: bool,
                               raw_query: str = "", raw_body: bytes = b"",
                               signature: str = "",
                               configured_verify_token: str,
                               app_secret: bytes,
                               clinic_phone_ids: dict[str, str]) -> dict:
    """Inspect GET or POST; POST always returns 503 until durable inbox exists."""
    if is_https_attested is not True or path != _META_PATH:
        raise PermissionError("Callback HTTPS/rota não autorizada")
    if method == "GET":
        if raw_body or signature:
            raise ValueError("Verificação GET com corpo/assinatura inesperado")
        challenge = verify_meta_subscription_query(
            raw_query=raw_query, configured_verify_token=configured_verify_token)
        return {
            "http_status": challenge["http_status"],
            "content_type": challenge["content_type"],
            "body": challenge["body"],
            "verified_subscription_challenge": True,
            "verified_post_queued": False,
            "messages_processed": 0, "messages_sent": 0,
            "appointments_created": 0, "simulation_only": True,
        }
    if method == "POST":
        if raw_query:
            raise ValueError("Callback POST não aceita consulta")
        result = inspect_signed_webhook(
            raw_body, signature, app_secret=app_secret,
            clinic_phone_ids=clinic_phone_ids)
        # No downstream durable queue exists. ACK=200 would cause the
        # provider to assume the payload was successfully received even though
        # messages/statuses would be discarded. Fail closed instead.
        return {
            "http_status": 503,
            "content_type": "text/plain; charset=utf-8",
            "body": "inbound_not_ready",
            "signature_verified": result["signature_verified"],
            "clinic_id": result["clinic_id"],
            "items_inspected": result["item_count"],
            "verified_post_queued": False,
            "provider_ack_allowed": False,
            "retry_guaranteed": False,
            "messages_processed": 0, "messages_sent": 0,
            "appointments_created": 0, "simulation_only": True,
        }
    raise ValueError("Método HTTP não permitido")
