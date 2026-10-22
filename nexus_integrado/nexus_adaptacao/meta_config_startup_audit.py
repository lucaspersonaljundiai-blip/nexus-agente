"""Private startup diagnostic for the Meta TEST NUMBER integration only.

Emits a single private Render log line *when explicitly enabled*.
No credential values, phone numbers, hostnames, patient content or message IDs.
No HTTP, database access, Meta API calls or configuration changes.
This diagnostic cannot prove authenticity of a secret, rotation, persistence,
provider subscriptions, or successful message delivery.
"""
from __future__ import annotations

import json
import logging
import re
from collections.abc import Mapping

_TEST_ID = "1368227223044885"
_NUMERIC = re.compile(r"[0-9]{5,20}\Z")


def status(env: Mapping[str, str]) -> dict[str, bool]:
    clinic = env.get("NEXUS_META_TEST_CLINIC_ID", "")
    phone = env.get("NEXUS_META_TEST_PHONE_NUMBER_ID", "")
    sender = env.get("NEXUS_META_ALLOWED_TEST_SENDER", "")
    secret = env.get("NEXUS_META_APP_SECRET", "")
    digest = env.get("NEXUS_META_EVENT_DIGEST_KEY", "")
    dsn = env.get("NEXUS_META_POSTGRES_DSN", "")
    routes_raw = env.get("NEXUS_META_CLINIC_PHONE_IDS_JSON", "")
    try:
        routes = json.loads(routes_raw)
    except (ValueError, TypeError):
        routes = None
    result = {
        "probe_enabled": env.get("NEXUS_META_PROBE_ENABLED") == "1",
        "verify_token_present": len(env.get("NEXUS_META_VERIFY_TOKEN", "")) >= 32,
        "app_secret_length_valid": isinstance(secret, str) and len(secret) >= 32,
        "test_phone_pinned": phone == _TEST_ID,
        "clinic_test_route_valid": (
            isinstance(clinic, str) and bool(clinic)
            and isinstance(routes, dict) and routes == {clinic: _TEST_ID}
        ),
        "allowed_sender_format_valid": (
            isinstance(sender, str) and bool(_NUMERIC.fullmatch(sender))
        ),
        "digest_key_length_valid": (
            isinstance(digest, str) and len(digest.encode("utf-8")) >= 32
        ),
        "database_url_format_valid": (
            isinstance(dsn, str) and dsn.startswith(("postgresql://", "postgres://"))
        ),
        "sandbox_receive_enabled": env.get("NEXUS_META_SANDBOX_ACK") == "1",
        "one_shot_reply_enabled": env.get("NEXUS_META_REPLY_ONE_SHOT_ENABLED") == "1",
        "outbound_approval_flag": env.get("NEXUS_META_OUTBOUND_OPERATOR_APPROVAL") == "1",
    }
    result["signature_stage_ready"] = (
        result["probe_enabled"]
        and result["app_secret_length_valid"]
        and result["clinic_test_route_valid"]
    )
    result["inbound_ack_preflight_ready"] = (
        result["signature_stage_ready"]
        and result["test_phone_pinned"]
        and result["allowed_sender_format_valid"]
        and result["digest_key_length_valid"]
        and result["database_url_format_valid"]
        and result["sandbox_receive_enabled"]
    )
    result["actual_meta_delivery_proven"] = False
    result["actual_database_commit_proven"] = False
    return result


def emit_once(env: Mapping[str, str], logger: logging.Logger | None = None) -> bool:
    """One private warning at server start; returns False if disabled."""
    if env.get("NEXUS_META_STARTUP_AUDIT") != "1":
        return False
    if logger is None:
        logger = logging.getLogger("nexus.meta.lab_preflight")
    logger.warning("NEXUS_META_LAB_PREFLIGHT %s", json.dumps(status(env), sort_keys=True))
    return True
