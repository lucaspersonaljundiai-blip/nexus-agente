"""Private startup diagnostic for the Meta TEST NUMBER integration only.

Emits a single private Render log line *when explicitly enabled*.
No credential values, phone numbers, hostnames, patient content or message IDs.
Optional database checks use a read-only transaction and log aggregate counts
of signed sandbox events only. No Meta API calls or configuration changes.
Static preflight booleans alone never prove delivery; persisted delivery
status rows are evidence of callbacks, not independent provider verification.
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
    # Presence/format checks only; never disclose credentials or token fragments.
    outbound_access = env.get("NEXUS_META_ACCESS_TOKEN", "")
    graph_version = env.get("NEXUS_META_GRAPH_VERSION", "")
    try:
        routes = json.loads(routes_raw)
    except (ValueError, TypeError):
        routes = None
    from .family_role_policy import allowed_patient_roles
    try:
        roles = allowed_patient_roles(env)
        role_policy_valid = True
    except PermissionError:
        roles = ()
        role_policy_valid = False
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
        "outbound_access_token_present": (
            isinstance(outbound_access, str)
            and len(outbound_access) >= 32
            and not any(character.isspace() for character in outbound_access)
        ),
        "outbound_graph_version_valid": (
            isinstance(graph_version, str)
            and bool(re.fullmatch(r"v[0-9]{1,2}\.[0-9]{1,2}", graph_version))
        ),
        # Feature gates only. Do not log participant details, phone numbers,
        # credentials, or consent state. A gate being open never proves a
        # patient is registered or that an outbound message was sent.
        "family_contacts_enabled": env.get("NEXUS_META_FAMILY_CONTACTS_ENABLED") == "1",
        "family_pilot_inbound_enabled": env.get("NEXUS_META_FAMILY_PILOT_ENABLED") == "1",
        "family_pilot_send_enabled": env.get("NEXUS_META_FAMILY_PILOT_SEND_ENABLED") == "1",
        "family_interactive_buttons_enabled": (
            env.get("NEXUS_META_FAMILY_INTERACTIVE_BUTTONS_ENABLED") == "1"
        ),
        "family_send_operator_approved": env.get("NEXUS_META_FAMILY_SEND_APPROVED") == "1",
        "family_test_role_pinned": (env.get("NEXUS_FAMILY_SEND_ALLOWED_ROLE") == "PAI"
                                    and roles == ('PAI',)),
        "family_role_policy_valid": role_policy_valid,
        "family_multi_role_opt_in": role_policy_valid and len(roles) > 1,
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
    result["outbound_preflight_ready"] = (
        result["inbound_ack_preflight_ready"]
        and result["outbound_access_token_present"]
        and result["outbound_graph_version_valid"]
        and result["one_shot_reply_enabled"]
        and result["outbound_approval_flag"]
    )
    # This is configuration readiness only, not a claim about actual
    # consent, calendar access, live patient use, or device delivery.
    result["family_pilot_inbound_gate_ready"] = (
        result["inbound_ack_preflight_ready"]
        and result["family_contacts_enabled"]
        and result["family_pilot_inbound_enabled"]
    )
    result["family_pilot_outbound_gate_ready"] = (
        result["family_pilot_inbound_gate_ready"]
        and result["family_pilot_send_enabled"]
        and result["family_send_operator_approved"]
        and result["family_role_policy_valid"]
        and env.get("NEXUS_FAMILY_SEND_ALLOWED_ROLE") == "PAI"
        and result["outbound_access_token_present"]
        and result["outbound_graph_version_valid"]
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

def check_database_readonly(env: Mapping[str, str]) -> dict[str, bool | int]:
    """Private, read-only Postgres connectivity and sandbox delivery audit.

    Runs only when a separate operator flag is explicitly enabled.
    Reads only aggregate counts, never event identifiers or message contents.
    No DDL, writes, password/hostname logging or side effects.
    Failure details (including database or network exception strings) are
    deliberately discarded.
    """
    dsn = env.get("NEXUS_META_POSTGRES_DSN", "")
    valid_dsn = isinstance(dsn, str) and dsn.startswith(
        ("postgresql://", "postgres://"))
    result = {
        "database_url_format_valid": valid_dsn,
        "database_probe_attempted": False,
        "database_connect_ok": False,
        "inbox_table_exists": False,
        "reply_claim_table_exists": False,
        "actual_meta_delivery_proven": False,
        "sandbox_status_audit_ok": False,
        "sandbox_test_inbound_rows": 0,
        "sandbox_sent_status_rows": 0,
        "sandbox_delivered_status_rows": 0,
        "sandbox_read_status_rows": 0,
        "sandbox_failed_status_rows": 0,
    }
    if env.get("NEXUS_META_DB_PREFLIGHT") != "1" or not valid_dsn:
        return result
    result["database_probe_attempted"] = True
    try:
        import psycopg

        # Postgres-level READ ONLY guard, bounded connection and statement.
        with psycopg.connect(dsn, connect_timeout=3) as conn:
            with conn.cursor() as cur:
                cur.execute("SET TRANSACTION READ ONLY")
                cur.execute("SET LOCAL statement_timeout = 3000")
                cur.execute(
                    "SELECT to_regclass('public.nexus_meta_sandbox_events') "
                    "IS NOT NULL, "
                    "to_regclass('public.nexus_meta_test_reply_attempts') "
                    "IS NOT NULL"
                )
                row = cur.fetchone()
                if not isinstance(row, tuple) or len(row) != 2:
                    return result
                result["database_connect_ok"] = True
                result["inbox_table_exists"] = row[0] is True
                result["reply_claim_table_exists"] = row[1] is True
                if result["inbox_table_exists"]:
                    # Aggregate signed test-only events; no identifiers, numbers,
                    # raw messages, or provider IDs leave the database.
                    cur.execute(
                        "SELECT kind, delivery_state, COUNT(*) "
                        "FROM public.nexus_meta_sandbox_events "
                        "WHERE clinic_id = %s AND kind IN ('message', 'status') "
                        "GROUP BY kind, delivery_state",
                        (env.get("NEXUS_META_TEST_CLINIC_ID", ""),),
                    )
                    status_keys = {
                        "sent": "sandbox_sent_status_rows",
                        "delivered": "sandbox_delivered_status_rows",
                        "read": "sandbox_read_status_rows",
                        "failed": "sandbox_failed_status_rows",
                    }
                    for kind, delivery_state, count in cur.fetchall():
                        if kind == "message":
                            result["sandbox_test_inbound_rows"] += int(count)
                        elif kind == "status":
                            key = status_keys.get(delivery_state)
                            if key:
                                result[key] += int(count)
                    result["sandbox_status_audit_ok"] = True
    except Exception:
        # Never print credentials, server names, query payload or stacktrace.
        pass
    return result


def emit_database_once(env: Mapping[str, str],
                       logger: logging.Logger | None = None) -> bool:
    """One private worker-start boolean and aggregate-count log, disabled by default."""
    if env.get("NEXUS_META_DB_PREFLIGHT") != "1":
        return False
    if logger is None:
        logger = logging.getLogger("nexus.meta.lab_db_preflight")
    logger.warning("NEXUS_META_LAB_DB_PREFLIGHT %s",
                   json.dumps(check_database_readonly(env), sort_keys=True))
    return True
