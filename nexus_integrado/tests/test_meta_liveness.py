"""Public HTTP liveness of the isolated Meta lab; no external calls or secrets."""
from __future__ import annotations

import os
import unittest
from io import BytesIO
from unittest.mock import patch

from nexus_adaptacao.meta_webhook_wsgi import application


class MetaLabHealthTests(unittest.TestCase):
    @staticmethod
    def request(method="GET", path="/healthz", query=""):
        received = {}
        def start(status, headers):
            received["status"] = status
            received["headers"] = dict(headers)

        env = {"PATH_INFO": path, "REQUEST_METHOD": method,
               "QUERY_STRING": query, "wsgi.input": BytesIO(b""),
               "CONTENT_TYPE": "", "CONTENT_LENGTH": ""}
        with patch.dict(os.environ, {
                "NEXUS_META_PROBE_ENABLED": "0",
                "NEXUS_META_SANDBOX_ACK": "0",
                "NEXUS_META_REPLY_ONE_SHOT_ENABLED": "0",
                "NEXUS_META_OUTBOUND_OPERATOR_APPROVAL": "0",
        }, clear=True):
            with patch("nexus_adaptacao.meta_webhook_application.inspect_signed_webhook") as signature:
                result = b"".join(application(env, start))
                signature.assert_not_called()
        return received["status"], received["headers"], result

    def test_liveness_is_independent_of_meta_credentials(self):
        status, headers, result = self.request()
        self.assertEqual(status, "200 OK")
        self.assertEqual(result, b"alive")
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertEqual(headers["Content-Length"], "5")

    def test_head_has_no_response_body(self):
        status, headers, result = self.request(method="HEAD")
        self.assertEqual(status, "200 OK")
        self.assertEqual(headers["Content-Length"], "0")
        self.assertEqual(result, b"")

    def test_no_query_string_accepted_at_health_endpoint(self):
        status, _, result = self.request(query="hub.verify_token=fake")
        self.assertEqual(status, "400 Bad Request")
        self.assertEqual(result, b"bad_request")

    def test_post_to_health_does_not_enable_receive_path(self):
        status, headers, result = self.request(method="POST")
        self.assertEqual(status, "405 Method Not Allowed")
        self.assertEqual(headers["Allow"], "GET, HEAD")
        self.assertEqual(result, b"method_not_allowed")

    def test_existing_webhook_remains_disabled(self):
        status, _, result = self.request(path="/webhooks/whatsapp")
        self.assertEqual(status, "503 Service Unavailable")
        self.assertEqual(result, b"disabled")

    def test_unrecognized_paths_remain_404(self):
        status, _, result = self.request(path="/")
        self.assertEqual(status, "404 Not Found")
        self.assertEqual(result, b"not_found")


if __name__ == "__main__":
    unittest.main()
