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


def _check_private_pilot_metadata():
    import logging
    import psycopg

    logger = logging.getLogger(__name__)
    try:
        with psycopg.connect(
            os.environ["NEXUS_META_POSTGRES_DSN"],
            connect_timeout=5,
            sslmode="require",
            options="-c default_transaction_read_only=on -c statement_timeout=5000",
        ) as connection:
            row = connection.execute("""SELECT current_database() = 'nexus_whatsapp_inbox_teste' AS correct_database,
       EXISTS (SELECT 1 FROM pg_catalog.pg_roles
               WHERE rolname = 'nexus_pilot_runtime_v1' AND rolcanlogin)
           AS runtime_login_exists,
       to_regnamespace('nexus_operator_v1') IS NOT NULL AS operator_schema_exists,
       to_regnamespace('nexus_identification_v1') IS NOT NULL AS identification_schema_exists,
       to_regnamespace('nexus_oauth_v1') IS NOT NULL AS oauth_schema_exists""").fetchone()
            connection.rollback()
        logger.warning(
            "Pilot database check: correct_database=%s runtime_login_exists=%s "
            "operator_schema_exists=%s identification_schema_exists=%s oauth_schema_exists=%s",
            *row,
        )
    except (KeyError, psycopg.Error):
        logger.warning("Pilot database check: unavailable")


_check_private_pilot_metadata()
