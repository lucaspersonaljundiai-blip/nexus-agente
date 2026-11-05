"""Authenticated, single-recipient operator messages on the existing Meta test line.

No sends on import, migration, GET, webhook, or retry. Every POST claims its
request ID durably before one Meta call. Meta enforces its messaging window;
this module never substitutes a template or sends an extra introductory message.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import re
import time
import urllib.error
import urllib.parse
import urllib.request

SEND_PATH = "/operator/whatsapp/send"
STATUS_PATH = "/operator/whatsapp/status"
ROUTES = frozenset((SEND_PATH, STATUS_PATH))
TEST_PHONE_ID = "1368227223044885"
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{7,95}\Z")
_PHONE = re.compile(r"[1-9][0-9]{9,14}\Z")
_VERSION = re.compile(r"v[0-9]{1,2}\.[0-9]{1,2}\Z")
_PROVIDER = re.compile(r"wamid\.[A-Za-z0-9._:+/=-]{1,490}\Z")
_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS nexus_operator_whatsapp_attempts (
       clinic_id TEXT NOT NULL, request_id TEXT NOT NULL,
       recipient_digest TEXT NOT NULL, payload_digest TEXT NOT NULL,
       claimed_at BIGINT NOT NULL, state TEXT NOT NULL
         CHECK(state IN ('attempted','accepted','rejected','unknown')),
       provider_digest TEXT, error_code BIGINT,
       PRIMARY KEY(clinic_id,request_id), UNIQUE(clinic_id,provider_digest)
    )""",
    """CREATE TABLE IF NOT EXISTS nexus_operator_whatsapp_receipts (
       clinic_id TEXT NOT NULL, provider_digest TEXT NOT NULL,
       recipient_digest TEXT NOT NULL, provider_state TEXT NOT NULL
         CHECK(provider_state IN ('sent','delivered','read','failed')),
       observed_at BIGINT NOT NULL, error_code BIGINT,
       PRIMARY KEY(clinic_id,provider_digest,recipient_digest,provider_state)
    )""",
)


class SendError(Exception):
    def __init__(self, code, status="400 Bad Request"):
        super().__init__(code)
        self.code, self.status = code, status


def _pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate field")
        result[key] = value
    return result


def _config(env):
    if env.get("NEXUS_OPERATOR_WHATSAPP_ENABLED") != "1":
        raise SendError("disabled", "503 Service Unavailable")
    config = {
        "clinic": env.get("NEXUS_META_TEST_CLINIC_ID", ""),
        "phone": env.get("NEXUS_META_TEST_PHONE_NUMBER_ID", ""),
        "recipient": env.get("NEXUS_OPERATOR_WHATSAPP_ALLOWED_TO", ""),
        "operator_token_digest": env.get("NEXUS_OPERATOR_WHATSAPP_TOKEN_SHA256", ""),
        "meta_token": env.get("NEXUS_META_ACCESS_TOKEN", ""),
        "version": env.get("NEXUS_META_GRAPH_VERSION", ""),
        "dsn": env.get("NEXUS_META_POSTGRES_DSN", ""),
        "key": env.get("NEXUS_META_EVENT_DIGEST_KEY", ""),
    }
    if (any(type(v) is not str for v in config.values())
            or not config["clinic"] or len(config["clinic"]) > 128
            or config["phone"] != TEST_PHONE_ID
            or not _PHONE.fullmatch(config["recipient"])
            or not _VERSION.fullmatch(config["version"])
            or not config["dsn"].startswith(("postgresql://", "postgres://"))
            or len(config["key"].encode()) < 32
            or not re.fullmatch(r"[0-9a-f]{64}", config["operator_token_digest"])
            or len(config["meta_token"]) < 32 or any(c.isspace() for c in config["meta_token"])):
        raise SendError("configuration_incomplete", "503 Service Unavailable")
    try:
        routes = json.loads(env.get("NEXUS_META_CLINIC_PHONE_IDS_JSON", ""),
                            object_pairs_hook=_pairs)
    except (ValueError, TypeError):
        raise SendError("configuration_incomplete", "503 Service Unavailable") from None
    if routes != {config["clinic"]: config["phone"]}:
        raise SendError("test_line_mismatch", "503 Service Unavailable")
    config["key"] = config["key"].encode()
    return config


def _connect(config):
    import psycopg
    return psycopg.connect(config["dsn"], connect_timeout=5,
                           options="-c statement_timeout=5000 -c lock_timeout=2000")


def _digest(config, *parts):
    return hmac.new(config["key"], "\0".join(parts).encode(), hashlib.sha256).hexdigest()


def migrate_if_enabled(env):
    """Explicit additive deployment migration; never performed by a request."""
    if env.get("NEXUS_OPERATOR_WHATSAPP_MIGRATE") != "1":
        return
    try:
        config = _config(env)
        with _connect(config) as conn:
            with conn.cursor() as cur:
                for statement in _SCHEMA:
                    cur.execute(statement)
    except Exception:
        logging.getLogger("nexus.operator.whatsapp").warning(
            "NEXUS_OPERATOR_WHATSAPP schema=unavailable")
    else:
        logging.getLogger("nexus.operator.whatsapp").warning(
            "NEXUS_OPERATOR_WHATSAPP schema=ready")


def _validate(document, config):
    if type(document) is not dict or set(document) != {"request_id", "to", "text"}:
        raise SendError("invalid_message_fields")
    request_id, recipient, text = (document[k] for k in ("request_id", "to", "text"))
    if type(request_id) is not str or not _ID.fullmatch(request_id):
        raise SendError("invalid_request_id")
    if type(recipient) is not str or recipient != config["recipient"]:
        raise SendError("recipient_not_authorized", "403 Forbidden")
    if (type(text) is not str or not text.strip() or len(text) > 4096
            or any(ord(c) < 32 and c not in "\n\t" for c in text)):
        raise SendError("invalid_text")
    recipient_digest = _digest(config, "operator-recipient", config["clinic"], recipient)
    payload_digest = _digest(config, "operator-payload", config["clinic"],
                             config["phone"], recipient, text)
    return request_id, recipient_digest, payload_digest


def _claim(config, request_id, recipient_digest, payload_digest):
    with _connect(config) as conn:
        with conn.cursor() as cur:
            cur.execute("""INSERT INTO nexus_operator_whatsapp_attempts
                (clinic_id,request_id,recipient_digest,payload_digest,claimed_at,state)
                VALUES(%s,%s,%s,%s,%s,'attempted')
                ON CONFLICT(clinic_id,request_id) DO NOTHING""",
                (config["clinic"], request_id, recipient_digest, payload_digest, int(time.time())))
            fresh = cur.rowcount == 1
            if not fresh:
                cur.execute("""SELECT recipient_digest,payload_digest FROM
                    nexus_operator_whatsapp_attempts WHERE clinic_id=%s AND request_id=%s""",
                    (config["clinic"], request_id))
                existing = cur.fetchone()
                if not existing or existing != (recipient_digest, payload_digest):
                    raise SendError("request_id_conflict", "409 Conflict")
    return fresh


def _numeric_error(document):
    if type(document) is dict:
        error = document.get("error")
        if type(error) is dict:
            code = error.get("code")
            if type(code) is int and 0 <= code <= 2147483647:
                return code
    return None


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _post_once(config, document):
    payload = {"messaging_product": "whatsapp", "recipient_type": "individual",
               "to": document["to"], "type": "text",
               "text": {"body": document["text"], "preview_url": False}}
    request = urllib.request.Request(
        "https://graph.facebook.com/" + config["version"] + "/" + config["phone"] + "/messages",
        data=json.dumps(payload, ensure_ascii=True).encode("ascii"), method="POST",
        headers={"Authorization": "Bearer " + config["meta_token"],
                 "Content-Type": "application/json", "Accept": "application/json"})
    try:
        with urllib.request.build_opener(_NoRedirect).open(request, timeout=10) as response:
            raw = response.read(8193)
            if response.status != 200 or len(raw) > 8192:
                return "unknown", None, None
            result = json.loads(raw, object_pairs_hook=_pairs)
            messages = result.get("messages") if type(result) is dict else None
            if (type(messages) is list and len(messages) == 1
                    and type(messages[0]) is dict
                    and type(messages[0].get("id")) is str
                    and _PROVIDER.fullmatch(messages[0]["id"])):
                return "accepted", messages[0]["id"], None
    except urllib.error.HTTPError as exc:
        try:
            raw = exc.read(8193)
            code = _numeric_error(json.loads(raw, object_pairs_hook=_pairs)) if len(raw) <= 8192 else None
            if 400 <= exc.code < 500 and code is not None:
                return "rejected", None, code
        except (ValueError, OSError):
            pass
        finally:
            exc.close()
    except (urllib.error.URLError, OSError, ValueError, TypeError):
        pass
    return "unknown", None, None


def status(config, request_id):
    if type(request_id) is not str or not _ID.fullmatch(request_id):
        raise SendError("invalid_request_id")
    with _connect(config) as conn:
        with conn.cursor() as cur:
            cur.execute("""SELECT state,provider_digest,recipient_digest,error_code FROM
                nexus_operator_whatsapp_attempts WHERE clinic_id=%s AND request_id=%s""",
                (config["clinic"], request_id))
            row = cur.fetchone()
            if not row:
                return {"request_id": request_id, "state": "not_attempted",
                        "provider_accepted": False, "delivery_confirmed": False,
                        "read_confirmed": False, "retry_allowed": False}
            receipts = []
            if row[1]:
                cur.execute("""SELECT provider_state,error_code FROM nexus_operator_whatsapp_receipts
                    WHERE clinic_id=%s AND provider_digest=%s AND recipient_digest=%s""",
                    (config["clinic"], row[1], row[2]))
                receipts = cur.fetchall()
    states = {r[0] for r in receipts}
    delivered = bool(states & {"delivered", "read"})
    failed = "failed" in states and not delivered
    return {"request_id": request_id,
            "state": "read" if "read" in states else "delivered" if delivered else "failed" if failed else row[0],
            "provider_accepted": row[0] == "accepted", "delivery_confirmed": delivered,
            "read_confirmed": "read" in states, "retry_allowed": False,
            "provider_error_code": next((r[1] for r in receipts if r[0] == "failed" and r[1] is not None), row[3])}


def send_once(config, document, *, pre_http_check=None):
    if pre_http_check is not None and not callable(pre_http_check):
        raise SendError("invalid_authority_check")
    document = dict(document) if type(document) is dict else document
    request_id, recipient_digest, payload_digest = _validate(document, config)
    if not _claim(config, request_id, recipient_digest, payload_digest):
        result = status(config, request_id)
        result["external_attempts_this_call"] = 0
        return result
    # Keep a claimed attempt closed when authority expires before HTTP.
    if pre_http_check is not None and pre_http_check() is not True:
        raise SendError("authority_unavailable", "503 Service Unavailable")
    state, provider_id, error_code = _post_once(config, document)
    provider_digest = (_digest(config, "operator-provider", config["clinic"],
                               config["phone"], recipient_digest, provider_id) if provider_id else None)
    try:
        with _connect(config) as conn:
            with conn.cursor() as cur:
                cur.execute("""UPDATE nexus_operator_whatsapp_attempts
                    SET state=%s,provider_digest=%s,error_code=%s
                    WHERE clinic_id=%s AND request_id=%s AND state='attempted'""",
                    (state, provider_digest, error_code, config["clinic"], request_id))
                if cur.rowcount != 1:
                    raise RuntimeError("claim changed")
        result = status(config, request_id)
    except Exception:
        return {"request_id": request_id, "state": "reconciliation_required",
                "provider_accepted": state == "accepted", "delivery_confirmed": False,
                "result_persisted": False, "external_attempts_this_call": 1, "retry_allowed": False}
    result.update(external_attempts_this_call=1, result_persisted=True)
    return result


def record_verified_statuses(raw, clinic_id, env):
    """Caller MUST validate Meta's signature and clinic route first.

    Preserve early receipts before the provider response is committed. Consume
    only receipts already bound to this operator sender; other pilot receipts
    continue through the existing receiver.
    """
    if env.get("NEXUS_OPERATOR_WHATSAPP_ENABLED") != "1":
        return False
    config = _config(env)
    if clinic_id != config["clinic"]:
        return False
    payload = json.loads(raw, object_pairs_hook=_pairs)
    entries = payload.get("entry", [])
    if type(entries) is not list or len(entries) != 1:
        return False
    changes = entries[0].get("changes", [])
    if type(changes) is not list or len(changes) != 1:
        return False
    value = changes[0].get("value", {})
    receipts = value.get("statuses", [])
    if (value.get("metadata", {}).get("phone_number_id") != config["phone"]
            or value.get("messages") or type(receipts) is not list or len(receipts) != 1):
        return False
    receipt = receipts[0]
    if (type(receipt) is not dict or receipt.get("recipient_id") != config["recipient"]
            or receipt.get("status") not in ("sent", "delivered", "read", "failed")
            or type(receipt.get("id")) is not str or not _PROVIDER.fullmatch(receipt["id"])):
        return False
    recipient_digest = _digest(config, "operator-recipient", clinic_id, config["recipient"])
    provider_digest = _digest(config, "operator-provider", clinic_id, config["phone"],
                               recipient_digest, receipt["id"])
    error_code = None
    errors = receipt.get("errors", [])
    if type(errors) is list and errors:
        error_code = _numeric_error({"error": errors[0]})
    with _connect(config) as conn:
        with conn.cursor() as cur:
            cur.execute("""SELECT 1 FROM nexus_operator_whatsapp_attempts
                WHERE clinic_id=%s AND recipient_digest=%s LIMIT 1""", (clinic_id, recipient_digest))
            if not cur.fetchone():
                return False
            cur.execute("""INSERT INTO nexus_operator_whatsapp_receipts
                (clinic_id,provider_digest,recipient_digest,provider_state,observed_at,error_code)
                VALUES(%s,%s,%s,%s,%s,%s)
                ON CONFLICT(clinic_id,provider_digest,recipient_digest,provider_state) DO NOTHING""",
                (clinic_id, provider_digest, recipient_digest, receipt["status"], int(time.time()), error_code))
            cur.execute("""SELECT 1 FROM nexus_operator_whatsapp_attempts
                WHERE clinic_id=%s AND provider_digest=%s AND recipient_digest=%s""",
                (clinic_id, provider_digest, recipient_digest))
            matched = cur.fetchone() is not None
    return matched


def application(environ, start_response, env):
    def answer(status_line, result):
        body = json.dumps(result, separators=(",", ":"), ensure_ascii=True).encode("ascii")
        start_response(status_line, [("Content-Type", "application/json; charset=utf-8"),
                                     ("Content-Length", str(len(body))), ("Cache-Control", "no-store"),
                                     ("X-Content-Type-Options", "nosniff"), ("Referrer-Policy", "no-referrer")])
        return [body]
    try:
        config = _config(env)
        auth = environ.get("HTTP_AUTHORIZATION", "")
        if (type(auth) is not str or not auth.startswith("Bearer ")
                or not 32 <= len(auth[7:]) <= 512
                or not hmac.compare_digest(hashlib.sha256(auth[7:].encode()).hexdigest(),
                                           config["operator_token_digest"])):
            raise SendError("unauthorized", "401 Unauthorized")
        path, method = environ.get("PATH_INFO"), environ.get("REQUEST_METHOD")
        if path == STATUS_PATH and method == "GET":
            query = urllib.parse.parse_qs(environ.get("QUERY_STRING", ""), keep_blank_values=True)
            if set(query) != {"request_id"} or len(query["request_id"]) != 1:
                raise SendError("invalid_status_query")
            return answer("200 OK", status(config, query["request_id"][0]))
        if path != SEND_PATH or method != "POST":
            raise SendError("method_not_allowed", "405 Method Not Allowed")
        if environ.get("QUERY_STRING"):
            raise SendError("unexpected_query")
        if environ.get("CONTENT_TYPE", "").lower().strip() not in (
                "application/json", "application/json; charset=utf-8"):
            raise SendError("json_required", "415 Unsupported Media Type")
        length = environ.get("CONTENT_LENGTH", "")
        if not isinstance(length, str) or not length.isascii() or not length.isdecimal() or len(length) > 6:
            raise SendError("length_required", "411 Length Required")
        size = int(length)
        if not 0 < size <= 65536:
            raise SendError("body_too_large", "413 Payload Too Large")
        raw = environ["wsgi.input"].read(size)
        if not isinstance(raw, bytes) or len(raw) != size:
            raise SendError("invalid_body")
        try:
            document = json.loads(raw, object_pairs_hook=_pairs)
        except (ValueError, UnicodeError):
            raise SendError("invalid_json") from None
        return answer("200 OK", send_once(config, document))
    except SendError as exc:
        return answer(exc.status, {"error": exc.code, "retry_allowed": False})
    except Exception:
        logging.getLogger("nexus.operator.whatsapp").warning(
            "NEXUS_OPERATOR_WHATSAPP request=storage_or_runtime_unavailable")
        return answer("503 Service Unavailable", {"error": "storage_or_runtime_unavailable", "retry_allowed": False})

