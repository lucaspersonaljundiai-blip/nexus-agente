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
    """
    phone = env.get("NEXUS_META_TEST_PHONE_NUMBER_ID", "")
    sender = env.get("NEXUS_META_ALLOWED_TEST_SENDER", "")
    secret = env.get("NEXUS_META_APP_SECRET", "")
    digest = env.get("NEXUS_META_EVENT_DIGEST_KEY", "")
    token = env.get("NEXUS_META_VERIFY_TOKEN", "")
    dsn = env.get("NEXUS_META_POSTGRES_DSN", "")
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
        "automatic_patient_replies_enabled": False,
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
    parser.add_argument("--private-test-run", action="store_true",
                        help="private authenticated terminal only; explicit new fixed-text approval")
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
        if args.private_test_run:
            import sys
            import getpass
            from .meta_test_reply_once import PrivateTestReplyApproval, send_private_approved_test_reply
            if (not sys.stdin.isatty() or not sys.stdout.isatty() or
                    env.get('NEXUS_META_PRIVATE_TEST_RUN_ENABLED') != '1'):
                raise PermissionError()
            # TTY/phrase are accident guards, NOT operator authentication. The
            # host terminal must already be authenticated/authorized externally.
            print('PRIVATE: authorization, recipient consent and permitted test cost must already be established.')
            approval = PrivateTestReplyApproval(
                approval_id=input('Exact externally approved run ID: '),
                operator_id=input('Authenticated operator ID: '),
                clinic_id=input('Approved clinic ID: '),
                recipient=getpass.getpass('Approved allowed test recipient (hidden): '),
                created_at=int(input('Approval creation UTC epoch seconds: ')),
                expires_at=int(input('Approval expiry UTC epoch seconds: ')))
            if input('Type SEND_THIS_NEW_APPROVED_FIXED_TEST: ') != 'SEND_THIS_NEW_APPROVED_FIXED_TEST':
                raise PermissionError()
            outcome = send_private_approved_test_reply(env, approval)
        else:
            outcome = send_operator_approved_test_reply(env)
    except Exception:
        # Deliberately do not include exception messages from provider,
        # database, HTTP transport or any embedded secret.
        print("BLOQUEADO: preflight/recibo de teste nao autorizado; nenhum reenvio")
        return 2
    if args.private_test_run and outcome.get("reconciliation_required") is True:
        print("RESULTADO_PENDENTE: reconciliar privadamente; nao reenviar")
        return 3
    if outcome.get("provider_accepted") is True:
        print("ACEITO_PELA_META: entrega nao comprovada; nao reenviar")
        return 0
    print("RESULTADO_INCERTO: conferir no provedor; nao reenviar")
    return 3


if __name__ == "__main__":
    raise SystemExit(main())
