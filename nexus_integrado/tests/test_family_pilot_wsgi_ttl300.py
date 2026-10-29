"""Offline WSGI wiring: real HMAC verification, mock storage/transport only.

Reuses Morpheus a0714ad9 caller delta. Not PostgreSQL, Meta or E2E evidence.
"""
from contextlib import contextmanager
import hashlib
import hmac
from io import BytesIO
import json
import os
import unittest
from unittest.mock import patch

# Never inherit opt-in startup smoke/transport flags from the test host.
with patch.dict(os.environ, {}, clear=True):
    from nexus_adaptacao import meta_webhook_wsgi as wsgi
from nexus_adaptacao import family_pilot_pg as pilot
from nexus_adaptacao import family_pilot_send_once as sender
from nexus_adaptacao import google_service_scram_pg as service
from nexus_adaptacao.family_pilot_schema import PilotSchemaUnavailable
from test_family_pilot_pg import forbid_real_io

PHONE = "1368227223044885"
SECRET = "synthetic-app-secret-not-real-1234567890"
ENV = {
    "NEXUS_META_PROBE_ENABLED": "1",
    "NEXUS_META_APP_SECRET": SECRET,
    "NEXUS_META_CLINIC_PHONE_IDS_JSON": json.dumps({"fixture-clinic": PHONE}),
    "NEXUS_META_FAMILY_PILOT_ENABLED": "1",
    "NEXUS_META_EVENT_DIGEST_KEY": "synthetic-digest-key-not-real-1234567890",
    "NEXUS_META_TEST_PHONE_NUMBER_ID": PHONE,
    "NEXUS_META_POSTGRES_DSN": "postgresql://unused-offline",
    # Deliberately enable gates in the isolated dict: storage failure must
    # prevent reaching even the mocked sender, independently of these gates.
    "NEXUS_META_FAMILY_PILOT_SEND_ENABLED": "1",
    "NEXUS_META_FAMILY_SEND_APPROVED": "1",
}
RAW = json.dumps({
    "object": "whatsapp_business_account",
    "entry": [{"changes": [{"field": "messages", "value": {
        "messaging_product": "whatsapp",
        "metadata": {"phone_number_id": PHONE},
        "messages": [{"from": "5511999900000", "id": "wamid.synthetic.ttl",
                      "timestamp": "1792965600", "type": "text",
                      "text": {"body": "NEXUS PILOTO"}}],
    }}]}],
}, separators=(",", ":")).encode()


class MissingSchema(Exception):
    def __init__(self, state):
        self.sqlstate = state


class FailingConnection:
    """Transaction double: first read-only schema check fails."""
    def __init__(self, state):
        self.state = state
        self.calls = []
        self.rolled_back = False
        self.exit_error = None
    def __enter__(self):
        return self
    def __exit__(self, kind, value, tb):
        self.rolled_back = kind is not None
        self.exit_error = value
        return False
    @contextmanager
    def cursor(self):
        # Cursor cleanup must not impersonate the connection transaction exit.
        yield self
    def execute(self, sql, args=()):
        self.calls.append(sql)
        if not sql.lstrip().startswith("SELECT"):
            raise AssertionError("Unexpected write before readiness")
        raise MissingSchema(self.state)


class FamilyPilotWSGITTLTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(forbid_real_io())

    def call(self, *, signature=None, enabled="1"):
        signed = "sha256=" + hmac.new(SECRET.encode(), RAW, hashlib.sha256).hexdigest()
        request = {
            "REQUEST_METHOD": "POST", "PATH_INFO": "/webhooks/whatsapp",
            "QUERY_STRING": "", "CONTENT_TYPE": "application/json",
            "CONTENT_LENGTH": str(len(RAW)), "wsgi.input": BytesIO(RAW),
            "HTTP_X_HUB_SIGNATURE_256": signed if signature is None else signature,
        }
        response = {}
        def start(status, headers):
            response.update(status=status, headers=dict(headers))
        with patch.dict(os.environ, ENV | {"NEXUS_META_FAMILY_PILOT_ENABLED": enabled},
                        clear=True):
            response["body"] = b"".join(wsgi.application(request, start))
        return response

    def test_verified_fictional_event_passes_explicit_300_to_caller(self):
        # ACK fixture only, not a claim of a real committed booking.
        result = {"new": False, "reply": None, "kind": "message",
                  "ack_authorized": True}
        with patch.object(pilot, "ingest_pilot_message", return_value=result) as ingest:
            with patch.object(sender, "send_prepared_reply_once") as send:
                response = self.call()
        self.assertEqual((response["status"], response["body"]), ("200 OK", b"ok"))
        ingest.assert_called_once()
        self.assertEqual(ingest.call_args.args, (RAW,))
        self.assertEqual(ingest.call_args.kwargs["clinic_id"], "fixture-clinic")
        self.assertEqual(ingest.call_args.kwargs["offer_ttl_seconds"], 300)
        send.assert_not_called()

    def test_missing_schema_returns_503_without_success_ack_or_send(self):
        for state in ("42P01", "42703"):
            with self.subTest(sqlstate=state):
                connection = FailingConnection(state)
                with patch.object(service, "connect_service", return_value=connection) as connect:
                    with patch.object(pilot, "ingest_pilot_message",
                                      wraps=pilot.ingest_pilot_message) as ingest:
                        with patch.object(sender, "send_prepared_reply_once") as send:
                            response = self.call()
                self.assertEqual(response["status"], "503 Service Unavailable")
                self.assertEqual(response["body"], b"inbox_unavailable")
                self.assertEqual(response["headers"]["Retry-After"], "300")
                connect.assert_called_once_with(
                    ENV["NEXUS_META_POSTGRES_DSN"], connect_timeout=5,
                    options="-c statement_timeout=5000 -c lock_timeout=2000")
                self.assertTrue(connection.rolled_back)
                self.assertIsInstance(connection.exit_error, PilotSchemaUnavailable)
                self.assertIsInstance(connection.exit_error.__cause__, MissingSchema)
                self.assertEqual(connection.exit_error.__cause__.sqlstate, state)
                self.assertEqual(len(connection.calls), 1)
                self.assertIn("FROM nexus_family_pilot_sessions", connection.calls[0])
                self.assertIn("WHERE FALSE", connection.calls[0])
                ingest.assert_called_once()
                self.assertEqual(ingest.call_args.kwargs["offer_ttl_seconds"], 300)
                send.assert_not_called()

    def test_invalid_signature_never_reaches_pilot_or_send(self):
        with patch.object(pilot, "ingest_pilot_message") as ingest:
            with patch.object(sender, "send_prepared_reply_once") as send:
                response = self.call(signature="sha256=" + "0"*64)
        self.assertEqual(response["status"], "403 Forbidden")
        ingest.assert_not_called()
        send.assert_not_called()

    def test_disabled_pilot_stays_disabled(self):
        with patch.object(pilot, "ingest_pilot_message") as ingest:
            with patch.object(sender, "send_prepared_reply_once") as send:
                response = self.call(enabled="0")
        self.assertEqual((response["status"], response["body"]),
                         ("503 Service Unavailable", b"inbox_not_ready"))
        ingest.assert_not_called()
        send.assert_not_called()


if __name__ == "__main__":
    unittest.main()
