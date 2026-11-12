"""Public entry point for the test-number inbox. Other pilot routes stay private."""
import os

from .meta_webhook_application import HEALTH_PATH, PATH, _answer, application as receive


# The shared handler also serves other modes. Reject any configuration that
# would give this process access to a sender, an operator or Google Calendar.
_INBOX_SETTINGS = frozenset({
    "NEXUS_META_PROBE_ENABLED",
    "NEXUS_META_VERIFY_TOKEN",
    "NEXUS_META_APP_SECRET",
    "NEXUS_META_CLINIC_PHONE_IDS_JSON",
    "NEXUS_META_TEST_PHONE_NUMBER_ID",
    "NEXUS_META_ALLOWED_TEST_SENDER",
    "NEXUS_META_EVENT_DIGEST_KEY",
    "NEXUS_META_POSTGRES_DSN",
    "NEXUS_META_SANDBOX_ACK",
})


def application(environ, start_response):
    path = environ.get("PATH_INFO")
    if path not in (PATH, HEALTH_PATH):
        return _answer(start_response, "404 Not Found", b"not_found")
    if any(key.startswith("NEXUS_") and key not in _INBOX_SETTINGS for key in os.environ):
        return _answer(start_response, "503 Service Unavailable", b"configuration_unavailable")
    return receive(environ, start_response)


def _check_received_test_minute():
    """Temporary internal, read-only check of the operator's November 11 test."""
    import hashlib
    import hmac
    import logging
    import psycopg

    log = logging.getLogger("gunicorn.error")
    try:
        clinic = "nexus-piloto"
        sender = os.environ["NEXUS_META_ALLOWED_TEST_SENDER"]
        key = os.environ["NEXUS_META_EVENT_DIGEST_KEY"].encode()
        digest = hmac.new(key, "\0".join(("sender", clinic, sender)).encode(),
                          hashlib.sha256).hexdigest()
        with psycopg.connect(os.environ["NEXUS_META_POSTGRES_DSN"],
                             connect_timeout=4, options="-c default_transaction_read_only=on -c statement_timeout=3000") as conn:
            if conn.execute("SELECT current_database()").fetchone()[0] != "nexus_whatsapp_inbox_teste":
                log.warning("NEXUS_PRIVATE_RECEIPT unexpected_database")
                return
            if conn.execute("SELECT to_regclass('public.nexus_meta_sandbox_events')").fetchone()[0] is None:
                log.info("NEXUS_PRIVATE_RECEIPT connected table_absent")
                return
            count, statuses, first_event, first_receipt = conn.execute(
                """SELECT count(*) FILTER (WHERE kind='message' AND sender_digest=%s),
                          count(*) FILTER (WHERE kind='status'),
                          min(event_timestamp) FILTER (WHERE kind='message' AND sender_digest=%s),
                          min(received_at) FILTER (WHERE kind='message' AND sender_digest=%s)
                   FROM public.nexus_meta_sandbox_events
                   WHERE clinic_id=%s AND received_at >= %s AND received_at < %s""",
                (digest, digest, digest, clinic, 1794444120, 1794444180)).fetchone()
        log.info("NEXUS_PRIVATE_RECEIPT connected messages=%s statuses=%s event_utc_epoch=%s received_utc_epoch=%s", count, statuses, first_event, first_receipt)
    except Exception as exc:
        log.warning("NEXUS_PRIVATE_RECEIPT check_unavailable reason=%s", type(exc).__name__)


_check_received_test_minute()
