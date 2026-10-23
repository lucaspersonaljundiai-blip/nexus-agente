"""Safe operator entry point for the isolated Meta WhatsApp test-number lab.

Default action is read-only: it does not connect to Meta or Postgres.
Sending requires an explicit CLI phrase AND the independent environment
gates already enforced by meta_test_reply_once.preflight. Not an HTTP route.
No credentials, phone numbers, SQL data, response bodies or stacktraces
are printed. No automatic retries.
"""
from __future__ import annotations

import argparse
import json
import os
import re
from collections.abc import Mapping

from .meta_test_reply_once import send_operator_approved_test_reply

_CONFIRM = "NEXUS-TESTE-ENVIO-UNICO"
_PINNED_TEST_PHONE_ID = "1368227223044885"
_SENDER = re.compile(r"[0-9]{5,20}\Z")


def status_only(env: Mapping[str, str]) -> dict:
    """Report *presence and switches*, never credentials or private values.

    A green configuration report is NOT proof of rotated credentials, valid
    Meta subscription, database connectivity, delivery or sender consent.
    The legacy automatic-replies field describes only the three configured
    family-lab dispatch switches, NOT runtime readiness or production state.
    Webhook routing, credentials, signed input, role, consent and a fresh
    durable reply claim remain independent prerequisites for a real send.
    """
    phone = env.get("NEXUS_META_TEST_PHONE_NUMBER_ID", "")
    sender = env.get("NEXUS_META_ALLOWED_TEST_SENDER", "")
    secret = env.get("NEXUS_META_APP_SECRET", "")
    digest = env.get("NEXUS_META_EVENT_DIGEST_KEY", "")
    token = env.get("NEXUS_META_VERIFY_TOKEN", "")
    dsn = env.get("NEXUS_META_POSTGRES_DSN", "")
    family_inbound = env.get("NEXUS_META_FAMILY_PILOT_ENABLED") == "1"
    family_send = env.get("NEXUS_META_FAMILY_PILOT_SEND_ENABLED") == "1"
    family_approved = env.get("NEXUS_META_FAMILY_SEND_APPROVED") == "1"
    family_dispatch = family_inbound and family_send and family_approved
    return {
        "test_number_pinned": phone == _PINNED_TEST_PHONE_ID,
        "get_verification_enabled": env.get("NEXUS_META_PROBE_ENABLED") == "1",
        "verify_token_present": isinstance(token, str) and len(token) >= 32,
        "signature_secret_present": isinstance(secret, str) and len(secret) >= 32,
        "digest_key_present": isinstance(digest, str) and len(digest.encode("utf-8")) >= 32,
        "sender_pinned": isinstance(sender, str) and bool(_SENDER.fullmatch(sender)),
        "database_url_present": isinstance(dsn, str) and dsn.startswith(
            ("postgresql://", "postgres://")),
        "sandbox_inbox_enabled": env.get("NEXUS_META_SANDBOX_ACK") == "1",
        "one_shot_reply_enabled": env.get("NEXUS_META_REPLY_ONE_SHOT_ENABLED") == "1",
        "operator_approval_enabled": env.get("NEXUS_META_OUTBOUND_OPERATOR_APPROVAL") == "1",
        "webhook_route_enabled": env.get("NEXUS_META_PROBE_ENABLED") == "1",
        "family_pilot_inbound_enabled": family_inbound,
        "family_pilot_send_enabled": family_send,
        "family_send_operator_approved": family_approved,
        "family_test_role_pinned": env.get("NEXUS_FAMILY_SEND_ALLOWED_ROLE") == "PAI",
        "family_reply_dispatch_enabled": family_dispatch,
        "automatic_patient_replies_enabled": family_dispatch,
        "automatic_reply_status_scope": "family_lab_dispatch_flags_only",
        "automatic_reply_runtime_status": "not_verified",
        "family_contact_consent_verified": False,
        "actual_meta_delivery_verified": False,
        "credentials_rotated_verified": False,
        "provider_subscription_verified": False,
        "database_commit_verified": False,
    }


def main(argv: list[str] | None = None, *, env: Mapping[str, str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="NEXUS Meta test-lab status (read-only by default)")
    parser.add_argument("--send", action="store_true",
                        help="attempt one pre-authorized lab-only reply")
    parser.add_argument("--confirm", default="",
                        help="one-shot operator acknowledgement phrase")
    args = parser.parse_args(argv)
    if env is None:
        env = os.environ
    if not args.send:
        print(json.dumps(status_only(env), sort_keys=True))
        return 0

    # A bare --send can NEVER trigger a provider request.
    if (args.confirm != _CONFIRM or
            env.get("NEXUS_META_PROBE_ENABLED") != "1" or
            env.get("NEXUS_META_SANDBOX_ACK") != "1" or
            env.get("NEXUS_META_REPLY_ONE_SHOT_ENABLED") != "1" or
            env.get("NEXUS_META_OUTBOUND_OPERATOR_APPROVAL") != "1"):
        print("BLOQUEADO: confirmacao operacional ou modo de laboratorio ausente")
        return 2
    try:
        outcome = send_operator_approved_test_reply(env)
    except Exception:
        # Deliberately do not include exception messages from provider,
        # database, HTTP transport or any embedded secret.
        print("BLOQUEADO: preflight/recibo de teste nao autorizado; nenhum reenvio")
        return 2
    if outcome.get("provider_accepted") is True:
        print("ACEITO_PELA_META: entrega nao comprovada; nao reenviar")
        return 0
    print("RESULTADO_INCERTO: conferir no provedor; nao reenviar")
    return 3


if __name__ == "__main__":
    raise SystemExit(main())
