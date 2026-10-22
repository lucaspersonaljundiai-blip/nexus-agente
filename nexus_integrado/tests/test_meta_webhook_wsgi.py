"""Isolated WSGI handshake and fail-closed POST tests: offline, no external calls."""
from __future__ import annotations

import hashlib
import hmac
from io import BytesIO
import json
import os
from unittest import TestCase
from unittest.mock import patch
from urllib.parse import urlencode

from nexus_adaptacao.meta_webhook_wsgi import application, MAX_BODY

TOKEN = "fake-verify-token-12345678901234567890"
SECRET = "not-a-real-meta-app-secret-1234567890"
PHONE = "12345678901"
BASE_ENV = {
    "NEXUS_META_PROBE_ENABLED": "1",
    "NEXUS_META_VERIFY_TOKEN": TOKEN,
    "NEXUS_META_APP_SECRET": SECRET,
    "NEXUS_META_CLINIC_PHONE_IDS_JSON": json.dumps({"clinic-test": PHONE}),
}


def payload(*, phone=PHONE, messages=False):
    value = {"messaging_product": "whatsapp",
             "metadata": {"phone_number_id": phone}}
    if messages:
        value["messages"] = [{"id": "wamid.synthetic.123",
                              "from": "mock-test-sender",
                              "type": "interactive"}]
    else:
        value["statuses"] = [{"id": "wamid.synthetic.123",
                              "status": "delivered", "timestamp": "1792600000"}]
    return json.dumps({"object": "whatsapp_business_account",
        "entry": [{"changes": [{"field": "messages", "value": value}]}]},
        separators=(",", ":"), sort_keys=True).encode()


def sign(raw):
    return "sha256=" + hmac.new(SECRET.encode(), raw, hashlib.sha256).hexdigest()


class MetaWebhookWSGITests(TestCase):
    def call(self, *, method="GET", query="", raw=b"", path="/webhooks/whatsapp",
             headers=None, overrides=None, content_length=None, content_type=None):
        e = {"REQUEST_METHOD": method, "PATH_INFO": path, "QUERY_STRING": query,
             "CONTENT_TYPE": content_type if content_type is not None else "application/json",
             "CONTENT_LENGTH": str(len(raw)) if content_length is None else content_length,
             "wsgi.input": BytesIO(raw),
             "HTTP_X_HUB_SIGNATURE_256": sign(raw)}
        if headers:
            e.update(headers)
        env = BASE_ENV.copy()
        if overrides:
            env.update(overrides)
        captured = {}

        def start_response(status, head):
            captured["status"] = status
            captured["headers"] = dict(head)

        with patch.dict(os.environ, env, clear=True):
            result = b"".join(application(e, start_response))
        return captured["status"], captured["headers"], result

    @staticmethod
    def subscription(token=TOKEN, challenge="01234567"):
        return urlencode({"hub.mode": "subscribe", "hub.verify_token": token,
                          "hub.challenge": challenge})

    def test_missing_enable_flag_denies_even_correct_challenge(self):
        status, _, _ = self.call(query=self.subscription(),
                                 overrides={"NEXUS_META_PROBE_ENABLED": "0"})
        self.assertTrue(status.startswith("503"))

    def test_valid_meta_subscription_challenge(self):
        status, headers, body = self.call(query=self.subscription())
        self.assertEqual(status, "200 OK")
        self.assertEqual(body, b"01234567")
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertNotIn(TOKEN.encode(), body)

    def test_meta_actual_six_field_subscription(self):
        # Captured live Meta verification format: dotted + underscore aliases.
        raw = self.subscription() + "&" + urlencode({
            "hub_mode": "subscribe", "hub_challenge": "01234567",
            "hub_verify_token": TOKEN})
        status, headers, body = self.call(query=raw)
        self.assertEqual(status, "200 OK")
        self.assertEqual(body, b"01234567")
        self.assertEqual(headers["Content-Type"], "text/plain; charset=utf-8")

    def test_mismatched_legacy_alias_denied(self):
        raw = self.subscription() + "&" + urlencode({
            "hub_mode": "subscribe", "hub_challenge": "99999999",
            "hub_verify_token": TOKEN})
        status, _, body = self.call(query=raw)
        self.assertEqual(status, "403 Forbidden")
        self.assertNotIn(b"01234567", body)

    def test_wrong_verify_token_with_matching_aliases_denied(self):
        raw = self.subscription("wrong-token") + "&" + urlencode({
            "hub_mode": "subscribe", "hub_challenge": "01234567",
            "hub_verify_token": "wrong-token"})
        status, _, body = self.call(query=raw)
        self.assertEqual(status, "403 Forbidden")
        self.assertNotIn(b"01234567", body)

    def test_partial_aliases_denied(self):
        raw = self.subscription() + "&hub_mode=subscribe"
        status, _, _ = self.call(query=raw)
        self.assertEqual(status, "403 Forbidden")

    def test_invalid_verify_token_never_leaks_challenge(self):
        status, _, body = self.call(query=self.subscription("wrong-token"))
        self.assertEqual(status, "403 Forbidden")
        self.assertNotIn(b"01234567", body)

    def test_extra_get_parameters_denied(self):
        status, _, _ = self.call(query=self.subscription() + "&debug=true")
        self.assertEqual(status, "403 Forbidden")

    def test_not_a_public_demo_route(self):
        status, _, _ = self.call(path="/", query=self.subscription())
        self.assertEqual(status, "404 Not Found")

    def test_non_supported_verb_denied(self):
        status, headers, _ = self.call(method="PUT")
        self.assertEqual(status, "405 Method Not Allowed")
        self.assertEqual(headers["Allow"], "GET, POST")

    def test_valid_signed_delivery_is_never_acked_or_processed(self):
        raw = payload()
        status, headers, body = self.call(method="POST", raw=raw)
        self.assertEqual(status, "503 Service Unavailable")
        self.assertEqual(body, b"inbox_not_ready")
        self.assertIn("Retry-After", headers)
        self.assertNotIn(b"wamid", body)

    def test_signed_patient_message_also_never_acked(self):
        status, _, body = self.call(method="POST", raw=payload(messages=True))
        self.assertEqual(status, "503 Service Unavailable")
        self.assertEqual(body, b"inbox_not_ready")

    def test_lab_gate_disabled_by_default_even_if_test_data(self):
        raw = payload()
        status, _, body = self.call(method="POST", raw=raw,
            overrides={"NEXUS_META_SANDBOX_ACK": "0",
                       "NEXUS_META_POSTGRES_DSN": "postgresql://unused/db",
                       "NEXUS_META_EVENT_DIGEST_KEY": "A"*40,
                       "NEXUS_META_TEST_PHONE_NUMBER_ID": PHONE,
                       "NEXUS_META_ALLOWED_TEST_SENDER": "5511999991111"})
        self.assertEqual(status, "503 Service Unavailable")
        self.assertEqual(body, b"inbox_not_ready")

    def test_lab_gate_ack_only_after_transaction_result(self):
        from unittest.mock import patch as mock_patch
        raw = json.dumps({"object":"whatsapp_business_account",
            "entry":[{"changes":[{"field":"messages", "value":{
                "messaging_product":"whatsapp",
                "metadata":{"phone_number_id":PHONE},
                "messages":[{"id":"wamid.synthetic.100","timestamp":"1792600000",
                             "from":"5511999991111","type":"text",
                             "text":{"body":"NEXUS TESTE"}}]}}]}]}).encode()
        overrides = {"NEXUS_META_SANDBOX_ACK": "1",
                     "NEXUS_META_POSTGRES_DSN": "postgresql://unused/db",
                     "NEXUS_META_EVENT_DIGEST_KEY": "A"*40,
                     "NEXUS_META_TEST_PHONE_NUMBER_ID": PHONE,
                       "NEXUS_META_ALLOWED_TEST_SENDER": "5511999991111"}
        with mock_patch("nexus_adaptacao.meta_test_pg_inbox.persist_test_events",
                        return_value={"ack_authorized": True}) as store:
            status, _, body = self.call(method="POST", raw=raw,
                                        overrides=overrides)
        self.assertEqual((status,body), ("200 OK",b"ok"))
        store.assert_called_once()

    def test_missing_test_sender_fail_closed_before_database(self):
        raw = payload()
        status, _, body = self.call(method="POST", raw=raw,
            overrides={"NEXUS_META_SANDBOX_ACK": "1",
                       "NEXUS_META_POSTGRES_DSN": "postgresql://unused/db",
                       "NEXUS_META_EVENT_DIGEST_KEY": "A"*40,
                       "NEXUS_META_TEST_PHONE_NUMBER_ID": PHONE})
        self.assertEqual(status, "503 Service Unavailable")
        self.assertEqual(body, b"not_configured")

    def test_lab_gate_rejects_unapproved_sender(self):
        raw = json.dumps({"object":"whatsapp_business_account",
            "entry":[{"changes":[{"field":"messages", "value":{
                "messaging_product":"whatsapp",
                "metadata":{"phone_number_id":PHONE},
                "messages":[{"id":"wamid.synthetic.100","timestamp":"1792600000",
                             "from":"5511888877777","type":"text",
                             "text":{"body":"NEXUS TESTE"}}]}}]}]}).encode()
        status, _, body = self.call(method="POST", raw=raw,
            overrides={"NEXUS_META_SANDBOX_ACK": "1",
                       "NEXUS_META_POSTGRES_DSN": "postgresql://unused/db",
                       "NEXUS_META_EVENT_DIGEST_KEY": "A"*40,
                       "NEXUS_META_TEST_PHONE_NUMBER_ID": PHONE,
                       "NEXUS_META_ALLOWED_TEST_SENDER": "5511999991111"})
        self.assertEqual(status, "403 Forbidden")
        self.assertEqual(body, b"forbidden")

    def test_lab_gate_acks_only_status_for_approved_recipient(self):
        from unittest.mock import patch as mock_patch
        raw = json.dumps({"object": "whatsapp_business_account",
            "entry": [{"changes": [{"field": "messages", "value": {
                "messaging_product": "whatsapp",
                "metadata": {"phone_number_id": PHONE},
                "statuses": [{"id": "wamid.synthetic.100",
                              "timestamp": "1792600000",
                              "recipient_id": "5511999991111",
                              "status": "delivered"}]}}]}]}).encode()
        overrides = {"NEXUS_META_SANDBOX_ACK": "1",
                     "NEXUS_META_POSTGRES_DSN": "postgresql://unused/db",
                     "NEXUS_META_EVENT_DIGEST_KEY": "A"*40,
                     "NEXUS_META_TEST_PHONE_NUMBER_ID": PHONE,
                     "NEXUS_META_ALLOWED_TEST_SENDER": "5511999991111"}
        with mock_patch("nexus_adaptacao.meta_test_pg_inbox.persist_test_events",
                        return_value={"ack_authorized": True}) as store:
            status, _, body = self.call(method="POST", raw=raw,
                                        overrides=overrides)
        self.assertEqual((status, body), ("200 OK", b"ok"))
        store.assert_called_once()

    def test_lab_gate_refuses_status_for_unapproved_recipient_without_commit(self):
        from unittest.mock import patch as mock_patch
        raw = json.dumps({"object": "whatsapp_business_account",
            "entry": [{"changes": [{"field": "messages", "value": {
                "messaging_product": "whatsapp",
                "metadata": {"phone_number_id": PHONE},
                "statuses": [{"id": "wamid.synthetic.100",
                              "timestamp": "1792600000",
                              "recipient_id": "5511888877777",
                              "status": "delivered"}]}}]}]}).encode()
        overrides = {"NEXUS_META_SANDBOX_ACK": "1",
                     "NEXUS_META_POSTGRES_DSN": "postgresql://unused/db",
                     "NEXUS_META_EVENT_DIGEST_KEY": "A"*40,
                     "NEXUS_META_TEST_PHONE_NUMBER_ID": PHONE,
                     "NEXUS_META_ALLOWED_TEST_SENDER": "5511999991111"}
        with mock_patch("nexus_adaptacao.meta_test_pg_inbox.persist_test_events") as store:
            status, _, body = self.call(method="POST", raw=raw,
                                        overrides=overrides)
        self.assertEqual((status, body), ("403 Forbidden", b"forbidden"))
        store.assert_not_called()

    def test_lab_gate_rejects_real_patient_message(self):
        raw = json.dumps({"object":"whatsapp_business_account",
            "entry":[{"changes":[{"field":"messages", "value":{
                "messaging_product":"whatsapp",
                "metadata":{"phone_number_id":PHONE},
                "messages":[{"id":"wamid.synthetic.100","timestamp":"1792600000",
                             "from":"5511999991111","type":"text",
                             "text":{"body":"Consulta do paciente"}}]}}]}]}).encode()
        status, _, body = self.call(method="POST", raw=raw,
            overrides={"NEXUS_META_SANDBOX_ACK": "1",
                       "NEXUS_META_POSTGRES_DSN": "postgresql://unused/db",
                       "NEXUS_META_EVENT_DIGEST_KEY": "A"*40,
                       "NEXUS_META_TEST_PHONE_NUMBER_ID": PHONE,
                       "NEXUS_META_ALLOWED_TEST_SENDER": "5511999991111"})
        self.assertEqual(status, "400 Bad Request")
        self.assertEqual(body, b"unsupported_test_event")

    def test_lab_gate_missing_database_fails_closed(self):
        raw = payload()
        status, _, body = self.call(method="POST", raw=raw,
            overrides={"NEXUS_META_SANDBOX_ACK": "1",
                       "NEXUS_META_POSTGRES_DSN": "",
                       "NEXUS_META_EVENT_DIGEST_KEY": "A"*40,
                       "NEXUS_META_TEST_PHONE_NUMBER_ID": PHONE,
                       "NEXUS_META_ALLOWED_TEST_SENDER": "5511999991111"})
        self.assertEqual(status, "503 Service Unavailable")
        self.assertEqual(body, b"not_configured")

    def test_wrong_tenant_is_denied(self):
        status, _, body = self.call(method="POST", raw=payload(phone="99999999999"))
        self.assertEqual(status, "403 Forbidden")
        self.assertNotIn(b"99999999999", body)

    def test_forged_signature_rejected_before_payload_processing(self):
        status, _, _ = self.call(method="POST", raw=payload(),
            headers={"HTTP_X_HUB_SIGNATURE_256": "sha256=" + "0" * 64})
        self.assertEqual(status, "403 Forbidden")

    def test_duplicate_signed_json_field_denied(self):
        raw = payload().replace(b'"object":"whatsapp_business_account"',
            b'"object":"whatsapp_business_account","object":"whatsapp_business_account"')
        status, _, _ = self.call(method="POST", raw=raw)
        self.assertEqual(status, "400 Bad Request")

    def test_invalid_signed_json_rejected(self):
        status, _, _ = self.call(method="POST", raw=b"{not-valid")
        self.assertEqual(status, "400 Bad Request")

    def test_absent_secret_prevents_post_verification(self):
        status, _, body = self.call(method="POST", raw=payload(),
                                   overrides={"NEXUS_META_APP_SECRET": ""})
        self.assertEqual(status, "503 Service Unavailable")
        self.assertEqual(body, b"not_configured")

    def test_missing_length_denied(self):
        status, _, _ = self.call(method="POST", raw=payload(), content_length="")
        self.assertEqual(status, "411 Length Required")

    def test_wrong_content_type_denied(self):
        status, _, _ = self.call(method="POST", raw=payload(),
                                 content_type="text/plain")
        self.assertEqual(status, "415 Unsupported Media Type")

    def test_oversize_denied_before_body_read(self):
        status, _, _ = self.call(method="POST", raw=b"", content_length=str(MAX_BODY+1))
        self.assertEqual(status, "413 Content Too Large")

    def test_wrong_length_denied(self):
        status, _, _ = self.call(method="POST", raw=payload(), content_length="1")
        self.assertIn(status.split()[0], ("400", "403"))

    def test_query_on_post_denied(self):
        status, _, _ = self.call(method="POST", raw=payload(), query="unexpected=1")
        self.assertEqual(status, "400 Bad Request")
