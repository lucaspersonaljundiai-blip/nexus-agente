"""Strict localhost HTTP header parsing and tenant-auth regression.

Fictional recording service, no patients, Google, Meta, invoices or provider calls.
"""
from datetime import datetime, timezone
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
from threading import Thread
import tempfile
import unittest

from nexus_adaptacao.access import AccessStore
from scheduling_server import make_handler


NOW = datetime(2026, 10, 21, 12, tzinfo=timezone.utc)
BODY = b'{"patient":"fictional"}'


class MockService:
    def __init__(self):
        self.calls = []

    def execute(self, identity, action, payload, *, now):
        self.calls.append((identity.clinic_id, identity.role, action, payload))
        return {"demo_only": True, "clinic_id": identity.clinic_id,
                "messages_sent": 0, "google_written": False}


class HeaderBoundaryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.access = AccessStore(Path(temp.name) / "access.sqlite")
        self.token = self.access.issue("clinic-a", role="operator", now=NOW).secret
        self.service = MockService()
        self.server = ThreadingHTTPServer(
            ("127.0.0.1", 0),
            make_handler(self.service, self.access, clock=lambda: NOW))
        worker = Thread(target=self.server.serve_forever, daemon=True)
        worker.start()
        self.addCleanup(worker.join, 3)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def headers(self):
        port = self.server.server_port
        return [
            ("Host", f"127.0.0.1:{port}"),
            ("Content-Type", "application/json"),
            ("Authorization", "Bearer " + self.token),
            ("Content-Length", str(len(BODY))),
        ]

    def send(self, extra=(), *, drop=(), replace=()):
        data = self.headers()
        data = [(k,v) for k,v in data if k not in drop]
        for name,value in replace:
            data = [(k,value if k==name else v) for k,v in data]
        data.extend(extra)
        conn = HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        conn.putrequest("POST", "/api/begin", skip_host=True,
                        skip_accept_encoding=True)
        for key, value in data:
            conn.putheader(key, value)
        conn.endheaders(message_body=BODY)
        response = conn.getresponse()
        status = response.status
        raw = response.read()
        conn.close()
        return status, json.loads(raw)

    def test_01_ordinary_request_reaches_only_bound_clinic(self):
        status, result = self.send()
        self.assertEqual(status, 200)
        self.assertEqual(result["clinic_id"], "clinic-a")
        self.assertEqual(len(self.service.calls), 1)

    def test_02_duplicate_bearer_auth_not_accepted(self):
        status, _ = self.send([("Authorization", "Bearer " + self.token)])
        self.assertEqual(status, 400)
        self.assertEqual(self.service.calls, [])

    def test_03_conflicting_bearer_auth_not_accepted(self):
        status, _ = self.send([("Authorization", "Bearer nx_" + "A" * 43)])
        self.assertEqual(status, 400)
        self.assertEqual(self.service.calls, [])

    def test_04_duplicate_content_length_denied(self):
        status, _ = self.send([("Content-Length", str(len(BODY)))])
        self.assertEqual(status, 400)
        self.assertEqual(self.service.calls, [])

    def test_05_conflicting_content_length_denied(self):
        status, _ = self.send([("Content-Length", "1")])
        self.assertEqual(status, 400)
        self.assertEqual(self.service.calls, [])

    def test_06_duplicate_content_type_denied(self):
        status, _ = self.send([("Content-Type", "application/json")])
        self.assertEqual(status, 400)
        self.assertEqual(self.service.calls, [])

    def test_07_duplicate_host_denied(self):
        status, _ = self.send([("Host", f"127.0.0.1:{self.server.server_port}")])
        self.assertEqual(status, 403)
        self.assertEqual(self.service.calls, [])

    def test_08_conflicting_host_denied(self):
        status, _ = self.send([("Host", "attacker.example")])
        self.assertEqual(status, 403)
        self.assertEqual(self.service.calls, [])

    def test_09_duplicate_origin_denied(self):
        origin = f"http://127.0.0.1:{self.server.server_port}"
        status, _ = self.send([("Origin", origin), ("Origin", origin)])
        self.assertEqual(status, 403)
        self.assertEqual(self.service.calls, [])

    def test_10_origin_must_match_exact_host(self):
        status, _ = self.send([("Origin", f"http://localhost:{self.server.server_port}")])
        self.assertEqual(status, 403)
        self.assertEqual(self.service.calls, [])

    def test_11_valid_matching_origin_allowed(self):
        origin = f"http://127.0.0.1:{self.server.server_port}"
        status, _ = self.send([("Origin", origin)])
        self.assertEqual(status, 200)
        self.assertEqual(len(self.service.calls), 1)

    def test_12_valid_localhost_host_and_origin_allowed(self):
        origin = f"http://localhost:{self.server.server_port}"
        status, _ = self.send([("Origin", origin)], replace=[("Host",f"localhost:{self.server.server_port}")])
        self.assertEqual(status, 200)
        self.assertEqual(len(self.service.calls), 1)

    def test_13_empty_transfer_encoding_header_is_denied(self):
        status, _ = self.send([("Transfer-Encoding", "")])
        self.assertEqual(status, 400)
        self.assertEqual(self.service.calls, [])

    def test_14_chunked_transfer_encoding_denied_even_with_length(self):
        status, _ = self.send([("Transfer-Encoding", "chunked")])
        self.assertEqual(status, 400)
        self.assertEqual(self.service.calls, [])

    def test_15_missing_host_denied(self):
        status, _ = self.send(drop=("Host",))
        self.assertEqual(status, 403)
        self.assertEqual(self.service.calls, [])

    def test_16_missing_bearer_denied(self):
        status, _ = self.send(drop=("Authorization",))
        self.assertEqual(status, 401)
        self.assertEqual(self.service.calls, [])

    def test_17_errors_do_not_echo_bearer(self):
        status, result = self.send([("Authorization", "Bearer " + self.token)])
        self.assertEqual(status, 400)
        self.assertNotIn(self.token, repr(result))


if __name__ == "__main__":
    unittest.main()
