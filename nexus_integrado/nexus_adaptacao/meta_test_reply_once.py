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


# Separate private operation; the legacy function and global claim above remain
# unchanged. Not called from HTTP, import, startup, or scheduled jobs.
from dataclasses import dataclass


@dataclass(frozen=True, repr=False)
class PrivateTestReplyApproval:
    """Exact reviewed run binding, NOT proof of operator authentication.

    Only an already authenticated, explicitly authorized private operator may
    supply this record. A string, DTO, TTY or env flag cannot prove that boundary.
    No public route may expose this function. Budget/test-account permission and
    actual recipient consent must be established by that operator before use.
    """
    approval_id: str
    operator_id: str
    clinic_id: str
    recipient: str
    created_at: int
    expires_at: int
    payload: str = _REPLY

    def __repr__(self):
        return 'PrivateTestReplyApproval(<private externally authorized run>)'


def _private_run_binding(config, approval, now):
    label = re.compile(r'[A-Za-z0-9_-]{1,96}\Z')
    if (type(approval) is not PrivateTestReplyApproval or type(now) is not int or
            type(approval.created_at) is not int or type(approval.expires_at) is not int or
            not 0 < approval.created_at <= now < approval.expires_at or
            not 0 < approval.expires_at - approval.created_at <= _KEY_WINDOW or
            any(type(v) is not str or not label.fullmatch(v)
                for v in (approval.approval_id, approval.operator_id)) or
            type(approval.clinic_id) is not str or approval.clinic_id != config['clinic'] or
            type(approval.recipient) is not str or approval.recipient != config['sender'] or
            type(approval.payload) is not str or approval.payload != _REPLY):
        raise PermissionError('Private test run unavailable; do not retry uncertain runs')
    body = json.dumps({'messaging_product': 'whatsapp', 'recipient_type': 'individual',
        'to': config['sender'], 'type': 'text', 'text': {'body': _REPLY}},
        separators=(',', ':'), sort_keys=True).encode('ascii')
    binding = json.dumps(['nexus-private-meta-test-run-v1', approval.approval_id,
        approval.operator_id, approval.clinic_id, config['phone'], config['url'],
        approval.recipient, approval.created_at, approval.expires_at, body.decode('ascii')],
        separators=(',', ':'), ensure_ascii=True).encode('ascii')
    digest = hmac.new(config['digest_key'], binding, hashlib.sha256).hexdigest()
    return 'private-test-run-v1:' + approval.approval_id, digest, body


def _claim_private_test_run(config, approval, key, binding, now):
    """Requires separately installed additive spec; never executes DDL."""
    import psycopg
    sender_digest = hmac.new(config['digest_key'],
        ('sender\0' + config['clinic'] + '\0' + config['sender']).encode(),
        hashlib.sha256).hexdigest()
    with psycopg.connect(config['dsn'], connect_timeout=5,
            options='-c statement_timeout=5000 -c lock_timeout=2000') as conn:
        with conn.cursor() as cur:
            # Both provider and ingestion times must be fresh. The trusted
            # existing inbox only persists the literal NEXUS TESTE, after HMAC.
            cur.execute('''SELECT event_key,event_timestamp,received_at
                FROM nexus_meta_sandbox_events WHERE clinic_id=%s
                  AND kind='message' AND sender_digest=%s
                  AND event_timestamp>%s AND event_timestamp<=%s
                  AND received_at>%s AND received_at<=%s
                ORDER BY received_at DESC,event_key DESC LIMIT 1''',
                (config['clinic'], sender_digest, now-_KEY_WINDOW, now,
                 max(approval.created_at-1, now-_KEY_WINDOW), now))
            row = cur.fetchone()
            if (row is None or len(row) != 3 or type(row[0]) is not str or not row[0] or
                    type(row[1]) is not int or type(row[2]) is not int or
                    not now-_KEY_WINDOW < row[1] <= now or
                    not max(approval.created_at-1, now-_KEY_WINDOW) < row[2] <= now):
                raise PermissionError('No fresh authenticated test receipt')
            deadline = min(approval.expires_at, row[1]+_KEY_WINDOW, row[2]+_KEY_WINDOW)
            cur.execute('''INSERT INTO nexus_meta_test_reply_attempts
                (clinic_id,inbound_event_key,claimed_at,state,run_binding_digest,
                 run_expires_at,source_event_key)
                VALUES (%s,%s,%s,'attempted',%s,%s,%s)
                ON CONFLICT DO NOTHING''',
                (config['clinic'], key, now, binding, approval.expires_at, row[0]))
            if cur.rowcount != 1:
                raise PermissionError('Run or inbound already consumed; no retry')
        # A commit exception exits without returning: never reach the provider.
    return deadline


class _PrivateReplyFailure(ValueError):
    """Internal sanitized classification, never carries provider text/body."""
    def __init__(self, stage, failure_class, *, http_status=None, meta_code=None, meta_subcode=None):
        super().__init__('Private test reply unconfirmed')
        self.diagnostic = {'failure_stage': stage, 'failure_class': failure_class,
            'http_status': http_status, 'meta_code': meta_code, 'meta_subcode': meta_subcode}


def _safe_http_status(value):
    return value if type(value) is int and 100 <= value <= 599 else None


def _safe_meta_number(value):
    # Only actual nonnegative signed-32-bit JSON integers, never strings/bools.
    return value if type(value) is int and 0 <= value <= 2147483647 else None


def _private_http_failure(error):
    """Bounded diagnostics only; even a definite HTTP error remains UNKNOWN."""
    from .integration_envelope import _reject_duplicate_json_fields
    code = subcode = None
    try:
        raw = error.read(4097)
        if type(raw) is bytes and len(raw) <= 4096:
            data = json.loads(raw, object_pairs_hook=_reject_duplicate_json_fields)
            detail = data.get('error') if type(data) is dict else None
            if type(detail) is dict:
                code = _safe_meta_number(detail.get('code'))
                subcode = _safe_meta_number(detail.get('error_subcode'))
    except Exception:
        pass
    finally:
        try:
            error.close()
        except Exception:
            pass
    return _PrivateReplyFailure('http', 'http_error',
        http_status=_safe_http_status(error.code), meta_code=code, meta_subcode=subcode)


def _private_transport_class(error):
    import ssl
    reason = error.reason if isinstance(error, urllib.error.URLError) else error
    if isinstance(reason, TimeoutError):
        return 'timeout'
    if isinstance(reason, ssl.SSLError):
        return 'tls_error'
    if isinstance(reason, (ConnectionError, OSError)):
        return 'connection_error'
    return 'transport_error'


def _private_test_post(config, body, *, clock, earliest, deadline):
    """One unchanged bounded POST, exposing only allowlisted diagnostics.

    No proxy/debug/key-log/redirects; no HTTP error permits retry. The current
    exception/response is classified in memory, never logged or persisted raw.
    """
    stage = 'setup'
    try:
        import ssl
        from pathlib import Path
        from .integration_envelope import _reject_duplicate_json_fields
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        paths = ssl.get_default_verify_paths()
        cafile = paths.openssl_cafile if paths.openssl_cafile and Path(paths.openssl_cafile).is_file() else None
        capath = paths.openssl_capath if paths.openssl_capath and Path(paths.openssl_capath).is_dir() else None
        if cafile is None and capath is None:
            raise ValueError('Platform TLS trust unavailable')
        context.load_verify_locations(cafile=cafile, capath=capath)
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect,
            urllib.request.HTTPSHandler(debuglevel=0, context=context))
        request = urllib.request.Request(config['url'], data=body, method='POST', headers={
            'Authorization': config['authorization'], 'Content-Type': 'application/json',
            'Accept': 'application/json'})
        stage = 'deadline'
        if not earliest <= int(clock()) < deadline:
            raise ValueError('Private test run expired before transport')
        stage = 'transport'
        with opener.open(request, timeout=10) as response:
            if response.status != 200:
                raise _PrivateReplyFailure('http', 'http_error', http_status=_safe_http_status(response.status))
            stage = 'response_read'
            raw = response.read(4097)
            if len(raw) > 4096:
                raise _PrivateReplyFailure('response_parse', 'response_too_large')
            stage = 'response_parse'
            data = json.loads(raw, object_pairs_hook=_reject_duplicate_json_fields)
            messages = data.get('messages') if type(data) is dict else None
            if (type(messages) is not list or len(messages) != 1 or type(messages[0]) is not dict or
                    type(messages[0].get('id')) is not str or
                    not re.fullmatch(r'wamid\.[A-Za-z0-9._:+/=-]{1,234}', messages[0]['id'])):
                raise ValueError('Unconfirmed provider acceptance')
            from .meta_test_pg_inbox import _outbound_provider_digest
            return _outbound_provider_digest(config['digest_key'], config['clinic'], messages[0]['id'])
    except _PrivateReplyFailure:
        raise
    except urllib.error.HTTPError as error:
        raise _private_http_failure(error) from None
    except Exception as error:
        failure_class = {
            'setup': 'setup_error', 'deadline': 'expired',
            'response_parse': 'invalid_response',
        }.get(stage, _private_transport_class(error))
        raise _PrivateReplyFailure(stage, failure_class) from None


def _finish_private_test_run(config, key, binding, state, provider_digest):
    import psycopg
    with psycopg.connect(config['dsn'], connect_timeout=5,
            options='-c statement_timeout=5000 -c lock_timeout=2000') as conn:
        with conn.cursor() as cur:
            cur.execute('''UPDATE nexus_meta_test_reply_attempts
                SET state=%s,provider_id_digest=%s WHERE clinic_id=%s
                  AND inbound_event_key=%s AND run_binding_digest=%s
                  AND state='attempted' ''',
                (state, provider_digest, config['clinic'], key, binding))
            if cur.rowcount != 1:
                raise ValueError('Private result acknowledgement unavailable')


def send_private_approved_test_reply(env, approval, *, clock=time.time):
    """PRIVATE authenticated-terminal boundary only; no automatic retry.

    Caller must already hold explicit approval for this exact fixed test and
    recipient; it cannot promote arbitrary IDs into authority. Original lab
    gates/recipient/channel stay required. Failed/uncertain claims burn the run
    if committed; changing its payload never creates a second approval attempt.
    A new approval is a separate human action, never generated here.
    """
    try:
        config = preflight(env)
        if env.get('NEXUS_META_PRIVATE_TEST_RUN_ENABLED') != '1':
            raise PermissionError()
        started = int(clock())
        key, binding, body = _private_run_binding(config, approval, started)
        deadline = _claim_private_test_run(config, approval, key, binding, started)
        fresh = int(clock())
        if not started <= fresh < deadline:
            raise PermissionError()
        _private_run_binding(config, approval, fresh)
    except Exception:
        raise PermissionError('Private test run unavailable; reconcile before any new attempt') from None
    accepted, provider_digest = False, None
    diagnostic = {'failure_stage': None, 'failure_class': None,
                  'http_status': None, 'meta_code': None, 'meta_subcode': None}
    try:
        provider_digest = _private_test_post(config, body, clock=clock, earliest=fresh, deadline=deadline)
        accepted = True
    except _PrivateReplyFailure as failure:
        diagnostic = failure.diagnostic.copy()
    except Exception:
        # Unexpected internal failure also cannot establish that nothing was sent.
        diagnostic.update(failure_stage='transport', failure_class='unexpected_error')
    persisted = False
    try:
        _finish_private_test_run(config, key, binding,
            'accepted' if accepted else 'unknown', provider_digest)
        persisted = True
    except Exception:
        if accepted:
            diagnostic.update(failure_stage='persistence', failure_class='storage_error')
    return {**diagnostic, 'provider_accepted': accepted, 'delivery_confirmed': False,
        'result_persisted': persisted, 'reconciliation_required': not accepted or not persisted,
        'retry_allowed': False, 'test_only': True}


def inspect_private_test_receipts(cursor, *, clinic_id: str, approval_id: str) -> dict:
    """Private READ-ONLY snapshot on a trusted, caller-owned database cursor.

    Not operator authentication, a receipt lease or a delivery-state mutator.
    Source tables/keys must share trusted sandbox custody. Never use timestamps
    to fill missing linkage. Unknown/null attempts or ambiguous evidence raise;
    absent/legacy-NULL status matches return correlation_available=False.
    Reports provider observations, not human reading or a new send permission.
    """
    try:
        if (type(clinic_id) is not str or not clinic_id or type(approval_id) is not str or
                not re.fullmatch(r'[A-Za-z0-9_-]{1,96}', approval_id)):
            raise ValueError()
        key = 'private-test-run-v1:' + approval_id
        query = ('SELECT state,provider_id_digest FROM nexus_meta_test_reply_attempts '
                 'WHERE clinic_id=%s AND inbound_event_key=%s')
        cursor.execute(query, (clinic_id, key))
        attempt = cursor.fetchone()
        if (not attempt or len(attempt) != 2 or attempt[0] != 'accepted' or
                type(attempt[1]) is not str or not re.fullmatch(r'[0-9a-f]{64}', attempt[1])):
            raise ValueError()
        # A provider identity reused by multiple claims is ambiguous, never
        # silently select the most recent approval. LIMIT 2 is sufficient.
        cursor.execute('SELECT inbound_event_key FROM nexus_meta_test_reply_attempts '
            'WHERE clinic_id=%s AND provider_id_digest=%s LIMIT 2', (clinic_id, attempt[1]))
        if cursor.fetchall() != [(key,)]:
            raise ValueError()
        cursor.execute('SELECT delivery_state FROM nexus_meta_sandbox_events '
            "WHERE clinic_id=%s AND kind='status' AND provider_id_digest=%s LIMIT 101",
            (clinic_id, attempt[1]))
        records = cursor.fetchall()
        if len(records) > 100 or any(type(r) is not tuple or len(r) != 1 or
                r[0] not in ('sent', 'delivered', 'read', 'failed') for r in records):
            raise ValueError()
        cursor.execute(query, (clinic_id, key))
        if cursor.fetchone() != attempt:
            raise ValueError()
        states = tuple(sorted({r[0] for r in records}))
        # No matches (including old NULL rows) is unavailable evidence, not
        # proof of non-delivery. Never promote an empty observation to success.
        return {'correlation_available': bool(states), 'observed_states': states,
            'provider_delivered_or_read': bool(set(states) & {'delivered', 'read'}),
            'provider_read_reported': 'read' in states,
            'provider_failure_reported': 'failed' in states,
            'retry_allowed': False}
    except Exception:
        raise ValueError('Private receipt correlation unavailable') from None
