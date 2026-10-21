"""Meta webhook GET and signed POST dry-run contract (no external effects)."""
import hashlib
import hmac
import json
import unittest
from urllib.parse import urlencode

from nexus_adaptacao.meta_webhook_http_contract import inspect_meta_http_contract


SECRET = b"fictional-meta-app-secret-32-bytes-or-longer-1234"
VERIFY = "fictional-webhook-verify-token-123456789012345"
PATH = "/integrations/meta/webhook"
PHONE = "123456789012345"


def fixture(phone=PHONE):
    raw = json.dumps({
        "object": "whatsapp_business_account",
        "entry": [{
            "changes": [{
                "field": "messages",
                "value": {
                    "messaging_product": "whatsapp",
                    "metadata": {"phone_number_id": phone},
                    "messages": [{"id": "fictional-inbound-1"}]
                }
            }]
        }]
    }, separators=(",", ":")).encode()
    return raw, "sha256=" + hmac.new(SECRET, raw, hashlib.sha256).hexdigest()


def inspect(**overrides):
    body, signature = fixture()
    fields = dict(method="POST", path=PATH, is_https_attested=True,
                  configured_verify_token=VERIFY, app_secret=SECRET,
                  clinic_phone_ids={"clinic-a": PHONE},
                  raw_body=body, signature=signature)
    fields.update(overrides)
    return inspect_meta_http_contract(**fields)


class MetaHTTPFailClosedTests(unittest.TestCase):
    def test_signed_post_not_acknowledged_without_durable_inbox(self):
        result = inspect()
        self.assertEqual(result["http_status"], 503)
        self.assertTrue(result["signature_verified"])
        self.assertFalse(result["provider_ack_allowed"])
        self.assertFalse(result["verified_post_queued"])
        self.assertFalse(result["retry_guaranteed"])
        self.assertEqual(result["items_inspected"], 1)
        self.assertEqual(result["messages_processed"], 0)
        self.assertEqual(result["appointments_created"], 0)
        self.assertEqual(result["messages_sent"], 0)

    def test_valid_meta_get_subscription_challenge(self):
        query = urlencode({"hub.mode": "subscribe",
                           "hub.verify_token": VERIFY, "hub.challenge": "0023456"})
        result = inspect(method="GET", raw_query=query, raw_body=b"", signature="")
        self.assertEqual(result["http_status"], 200)
        self.assertEqual(result["body"], "0023456")
        self.assertFalse(result["verified_post_queued"])
        self.assertFalse(result["simulation_only"] is False)

    def test_bad_get_challenge_does_not_echo(self):
        query = urlencode({"hub.mode": "subscribe",
                           "hub.verify_token": "wrong-secret", "hub.challenge": "101"})
        with self.assertRaises(PermissionError):
            inspect(method="GET", raw_query=query, raw_body=b"", signature="")

    def test_http_or_wrong_route_are_blocked(self):
        for changes in ({"is_https_attested": False}, {"path": "/"},
                        {"path": "/simulacao"}, {"is_https_attested": 1}):
            with self.subTest(changes=changes), self.assertRaises(PermissionError):
                inspect(**changes)

    def test_unsigned_or_tampered_post_rejected(self):
        for sig in ("", "sha256=" + "0"*64, "not-a-signature"):
            with self.subTest(signature=sig), self.assertRaises(PermissionError):
                inspect(signature=sig)
        body, sig = fixture()
        with self.assertRaises(PermissionError):
            inspect(raw_body=body + b" ")

    def test_unknown_or_cross_clinic_phone_rejected(self):
        body, signature = fixture(phone="987654321098765")
        with self.assertRaises(PermissionError):
            inspect(raw_body=body, signature=signature)
        with self.assertRaises(ValueError):
            inspect(clinic_phone_ids={
                "clinic-a": PHONE, "clinic-b": PHONE})

    def test_post_with_query_cannot_skip_signature_validation(self):
        with self.assertRaises(ValueError):
            inspect(raw_query="code=secret")

    def test_get_with_post_body_cannot_skip_signature_validation(self):
        query = urlencode({"hub.mode": "subscribe",
                           "hub.verify_token": VERIFY, "hub.challenge": "101"})
        with self.assertRaises(ValueError):
            inspect(method="GET", raw_query=query)

    def test_methods_cannot_trigger_booking(self):
        for method in ("PUT", "DELETE", "PATCH", "HEAD"):
            with self.subTest(method=method), self.assertRaises(ValueError):
                inspect(method=method)

    def test_invalid_nested_duplicate_json_keys_are_rejected(self):
        body = b'{"object":"whatsapp_business_account","object":"other","entry":[]}'
        signature = "sha256=" + hmac.new(SECRET, body, hashlib.sha256).hexdigest()
        with self.assertRaises(ValueError):
            inspect(raw_body=body, signature=signature)


if __name__ == "__main__":
    unittest.main()
