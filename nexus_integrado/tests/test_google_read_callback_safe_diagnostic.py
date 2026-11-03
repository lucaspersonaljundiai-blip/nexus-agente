"""Offline regression: Google callback diagnostic must not expose OAuth secrets."""
import json
import unittest
from unittest.mock import patch
from nexus_adaptacao.google_read_consent_ui import ReadConsentUI


class _Backend:
    def __init__(self, status, payload):
        self.status, self.payload = status, payload

    def __call__(self, environ, start):
        body = json.dumps(self.payload).encode("utf-8")
        start(self.status, [("Content-Type", "application/json")])
        return [body]


class TestSafeCallbackDiagnostic(unittest.TestCase):
    def callback(self, status, payload):
        ui = object.__new__(ReadConsentUI)
        ui.oauth = _Backend(status, payload)
        response = []
        with patch("nexus_adaptacao.google_read_consent_ui._AUDIT.warning") as log:
            html = b"".join(ui.callback({"QUERY_STRING": "code=SENSITIVE_CODE&state=SENSITIVE_STATE",
                "HTTP_COOKIE": "session=SENSITIVE_COOKIE"},
                lambda code, headers: response.append(code))).decode("utf-8")
        return response[0], html, log

    def test_three_private_categories_keep_identical_public_message(self):
        categories = ("callback_rejected", "authorization_incomplete", "account_binding_unverified")
        outputs = []
        for category in categories:
            status, html, log = self.callback("403 Forbidden", {"error": category, "token": "SENSITIVE_TOKEN"})
            self.assertEqual(status, "403 Forbidden")
            self.assertNotIn(category, html)
            self.assertNotIn("SENSITIVE", html)
            log.assert_called_once_with("NEXUS_GOOGLE_READ_CALLBACK category=%s", category)
            self.assertNotIn("SENSITIVE", str(log.call_args))
            outputs.append(html)
        self.assertEqual(len(set(outputs)), 1)

    def test_unknown_or_non_403_failure_does_not_log_payload(self):
        for status, payload in (("403 Forbidden", {"error": "SENSITIVE_TOKEN"}),
                                ("503 Service Unavailable", {"error": "callback_rejected"}),
                                ("403 Forbidden", {"error": ["callback_rejected"]})):
            _, html, log = self.callback(status, payload)
            log.assert_not_called()
            self.assertNotIn("SENSITIVE_TOKEN", html)


if __name__ == "__main__":
    unittest.main()
