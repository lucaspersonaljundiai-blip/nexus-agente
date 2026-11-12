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
