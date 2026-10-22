"""One-shot, operator-only Meta WhatsApp TEST NUMBER reply.

INERT BY DEFAULT. This module is intentionally separate from inbound webhook
execution and the NEXUS patient scheduling/outbox engines. It is NOT an
automatic responder or a production message transport.

The only permitted text is 'NEXUS TESTE OK', to the explicitly approved
laboratory sender. A successful durable incoming NEXUS TESTE receipt in the
same PostgreSQL sandbox is mandatory. Claim/commit occurs BEFORE the HTTP call
and never retries ambiguous outcomes: zero automatic duplicates, at the cost
of manual reconciliation if the network fails.

Neither the access token nor full sender numbers/message IDs are logged or
persisted. HTTPS destination is fixed to graph.facebook.com.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import re
import time
import urllib.error
import urllib.request
from collections.abc import Mapping

_REPLY = "NEXUS TESTE OK"
# Meta temporary TEST NUMBER only; never a production WABA phone number ID.
_PINNED_TEST_PHONE_ID = "1368227223044885"
_VERSION = re.compile(r"v[0-9]{1,2}\.[0-9]{1,2}\Z")
_PHONE = re.compile(r"[0-9]{5,20}\Z")
_KEY_WINDOW = 15 * 60

_SCHEMA = """CREATE TABLE IF NOT EXISTS nexus_meta_test_reply_attempts (
    clinic_id TEXT NOT NULL,
    inbound_event_key TEXT NOT NULL,
    claimed_at BIGINT NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('attempted','accepted','unknown')),
    provider_id_digest TEXT,
    PRIMARY KEY(clinic_id,inbound_event_key)
)"""


def _required(env: Mapping[str, str], key: str) -> str:
    value = env.get(key, "")
    if not isinstance(value, str) or not value:
        raise ValueError("Missing Meta sandbox configuration")
    return value


def preflight(env: Mapping[str, str]) -> dict:
    """Enforce TWO explicit outbound gates plus existing gated inbound ACK."""
    if not isinstance(env, Mapping):
        raise ValueError("Invalid environment")
    if (env.get("NEXUS_META_REPLY_ONE_SHOT_ENABLED") != "1" or
            env.get("NEXUS_META_OUTBOUND_OPERATOR_APPROVAL") != "1" or
            env.get("NEXUS_META_SANDBOX_ACK") != "1"):
        raise PermissionError("Outbound laboratory reply not approved")
    clinic = _required(env, "NEXUS_META_TEST_CLINIC_ID")
    phone = _required(env, "NEXUS_META_TEST_PHONE_NUMBER_ID")
    sender = _required(env, "NEXUS_META_ALLOWED_TEST_SENDER")
    version = _required(env, "NEXUS_META_GRAPH_VERSION")
    secret = _required(env, "NEXUS_META_ACCESS_TOKEN")
    key = _required(env, "NEXUS_META_EVENT_DIGEST_KEY")
    dsn = _required(env, "NEXUS_META_POSTGRES_DSN")
    routes = _required(env, "NEXUS_META_CLINIC_PHONE_IDS_JSON")
    if (not _PHONE.fullmatch(phone) or not _PHONE.fullmatch(sender)
            or not hmac.compare_digest(phone, _PINNED_TEST_PHONE_ID)
            or not _VERSION.fullmatch(version)
            or len(secret) < 32 or any(x.isspace() for x in secret)
            or len(key.encode("utf-8")) < 32
            or not dsn.startswith(("postgresql://", "postgres://"))):
        raise ValueError("Invalid Meta sandbox configuration")
    try:
        routes_dict = json.loads(routes)
    except (TypeError, json.JSONDecodeError):
        raise ValueError("Invalid Meta sandbox routing") from None
    if routes_dict != {clinic: phone}:
        raise PermissionError("Unapproved laboratory clinic or phone")
    return {
        "clinic": clinic, "phone": phone, "sender": sender,
        "url": "https://graph.facebook.com/" + version + "/" + phone + "/messages",
        "authorization": "Bearer " + secret, "digest_key": key.encode("utf-8"),
        "dsn": dsn,
    }


def _claim_one_receipt(config: dict, *, now: int) -> str:
    """Atomically reserve one recent, verified inbound event before network IO."""
    import psycopg

    sender_digest = hmac.new(config["digest_key"],
        ("sender\0" + config["clinic"] + "\0" + config["sender"]).encode("utf-8"),
        hashlib.sha256).hexdigest()
    with psycopg.connect(config["dsn"], connect_timeout=5) as conn:
        with conn.cursor() as cur:
            # No patient payload, contact phone or medical information stored.
            cur.execute(_SCHEMA)
            cur.execute("""SELECT event_key FROM nexus_meta_sandbox_events
                WHERE clinic_id = %s AND kind = 'message'
                  AND sender_digest = %s
                  AND received_at >= %s AND received_at <= %s
                ORDER BY received_at DESC, event_key DESC LIMIT 1""",
                (config["clinic"], sender_digest, now - _KEY_WINDOW, now + 60))
            row = cur.fetchone()
            if row is None:
                raise PermissionError("No recent authenticated laboratory receipt")
            # One global claim for this explicit operator approval, never one
            # claim per inbound message. This makes redeploys/restarts incapable
            # of sending a second test message with the same approval.
            event_key = "lab-single-reply-user-approved-2026-10-22"
            cur.execute("""INSERT INTO nexus_meta_test_reply_attempts
                (clinic_id, inbound_event_key, claimed_at, state)
                VALUES (%s, %s, %s, 'attempted')
                ON CONFLICT (clinic_id, inbound_event_key) DO NOTHING""",
                (config["clinic"], event_key, now))
            if cur.rowcount != 1:
                raise PermissionError("Already attempted; manual reconciliation required")
        # Commit claim before sending. If a request times out, never auto-retry.
    return event_key


def _record_result(config: dict, event_key: str, state: str,
                   provider_id_digest: str | None) -> None:
    import psycopg

    with psycopg.connect(config["dsn"], connect_timeout=5) as conn:
        with conn.cursor() as cur:
            cur.execute("""UPDATE nexus_meta_test_reply_attempts
                SET state = %s, provider_id_digest = %s
                WHERE clinic_id = %s AND inbound_event_key = %s
                  AND state = 'attempted'""",
                (state, provider_id_digest, config["clinic"], event_key))


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, msg, headers, newurl):
        return None


def send_operator_approved_test_reply(env: Mapping[str, str],
                                      *, now: int | None = None) -> dict:
    """Exactly one external request, never from incoming HTTP callbacks.

    NO RETRIES. A network exception means UNKNOWN, not failed; operator must
    inspect status on Meta separately. This does not confirm delivery.
    """
    config = preflight(env)
    if now is None:
        now = int(time.time())
    if type(now) is not int or now <= 0:
        raise ValueError("Invalid timestamp")
    event_key = _claim_one_receipt(config, now=now)
    body = json.dumps({
        "messaging_product": "whatsapp", "recipient_type": "individual",
        "to": config["sender"], "type": "text", "text": {"body": _REPLY},
    }, separators=(",", ":"), ensure_ascii=True).encode("ascii")
    request = urllib.request.Request(
        config["url"], data=body, method="POST",
        headers={
            "Authorization": config["authorization"],
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
    )
    state = "unknown"
    id_digest = None
    try:
        # Explicit redirect rejection prevents bearer token forwarding.
        opener = urllib.request.build_opener(_NoRedirect)
        with opener.open(request, timeout=10) as response:
            if response.status != 200:
                raise RuntimeError("Unconfirmed provider acceptance")
            raw = response.read(4097)
            if len(raw) > 4096:
                raise ValueError("Unexpected provider response")
            document = json.loads(raw)
            messages = document.get("messages")
            if (not isinstance(messages, list) or len(messages) != 1 or
                    not isinstance(messages[0], dict) or
                    not isinstance(messages[0].get("id"), str) or
                    not messages[0]["id"].startswith("wamid.")):
                raise ValueError("Missing provider message receipt")
            id_digest = hmac.new(config["digest_key"],
                ("outbound\0" + config["clinic"] + "\0" +
                 messages[0]["id"]).encode("utf-8"), hashlib.sha256).hexdigest()
            state = "accepted"
    except (urllib.error.URLError, OSError, ValueError, RuntimeError,
            KeyError, TypeError, json.JSONDecodeError):
        # Never expose Meta's error response, token, recipient or raw payload.
        # An unsuccessful HTTP call can still have been accepted by the provider.
        pass
    finally:
        _record_result(config, event_key, state, id_digest)
    return {
        "provider_accepted": state == "accepted",
        "delivery_confirmed": False,
        "external_attempts": 1,
        "automated_patient_reply": False,
        "reply_text": _REPLY,
        "retry_allowed": False,
        "test_only": True,
    }
