"""Loopback HTTP regression: strict JSON and live credential checks.

All operations are performed against a recording stub, not patient databases.
There is no Google/Meta transport or real scheduling mutation.
"""
from datetime import datetime, timedelta, timezone
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
from threading import Thread
import tempfile
import unittest

from nexus_adaptacao.access import AccessStore
from scheduling_server import make_handler, _decode_request_json


NOW = datetime(2026, 10, 21, 12, tzinfo=timezone.utc)


class RecordingService:
    def __init__(self):
        self.calls = []

    def execute(self, identity, action, payload, *, now):
        self.calls.append((identity, action, payload, now))
        return {"demo_only": True, "clinic_id": identity.clinic_id,
                "action": action, "google_written": False,
                "messages_sent": 0}


class RevokingAccess:
    """Revoke just after the first authentication, before dispatch."""
    def __init__(self, base, credential_id):
        self.base = base
        self.credential_id = credential_id
        self.calls = 0

    def authenticate(self, token, *, now):
        self.calls += 1
        identity = self.base.authenticate(token, now=now)
        if self.calls == 1:
            self.base.revoke(self.credential_id, now=now)
        return identity


class SchedulingStrictHTTPBoundaryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.access = AccessStore(Path(temp.name) / "tokens.sqlite")
        self.token = self.access.issue("clinic-a", role="operator", now=NOW)
        self.service = RecordingService()
        self._start(self.access, lambda: NOW)

    def _start(self, access, clock):
        server = ThreadingHTTPServer(
            ("127.0.0.1", 0),
            make_handler(self.service, access, clock=clock))
        runner = Thread(target=server.serve_forever, daemon=True)
        runner.start()
        self.addCleanup(runner.join, 3)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.server = server

    def post(self, payload='{"patient":"test-fixture"}', token=None, *, server=None):
        endpoint = server or self.server
        conn = HTTPConnection("127.0.0.1", endpoint.server_port, timeout=5)
        conn.request("POST", "/api/begin", body=payload.encode("utf-8"),
                     headers={"Content-Type": "application/json",
                              "Authorization": "Bearer " + (
                                  self.token.secret if token is None else token)})
        response = conn.getresponse()
        data = response.read()
        code = response.status
        conn.close()
        return code, json.loads(data)

    def test_plain_valid_object_still_executes(self):
        status, payload = self.post()
        self.assertEqual(status, 200)
        self.assertEqual(payload["clinic_id"], "clinic-a")
        self.assertEqual(len(self.service.calls), 1)
        self.assertEqual(self.service.calls[0][0].role, "operator")

    def test_nested_json_object_remains_valid(self):
        code, _ = self.post('{"patient":"fictional","filters":{"day":"monday"}}')
        self.assertEqual(code, 200)

    def test_duplicate_patient_key_does_not_dispatch(self):
        status, _ = self.post('{"patient":"one","patient":"two"}')
        self.assertEqual(status, 400)
        self.assertEqual(self.service.calls, [])

    def test_nested_duplicate_key_does_not_dispatch(self):
        status, _ = self.post('{"patient":"p","meta":{"clinic":"A","clinic":"B"}}')
        self.assertEqual(status, 400)
        self.assertEqual(self.service.calls, [])

    def test_different_clinic_alias_in_duplicate_json_does_not_dispatch(self):
        status, body = self.post('{"clinic_id":"clinic-a","clinic_id":"clinic-b"}')
        self.assertEqual(status, 400)
        self.assertNotIn("clinic-b", str(body))
        self.assertEqual(self.service.calls, [])

    def test_nan_never_reaches_scheduling(self):
        code, _ = self.post('{"number":NaN}')
        self.assertEqual(code, 400)
        self.assertEqual(self.service.calls, [])

    def test_infinity_never_reaches_scheduling(self):
        code, _ = self.post('{"number":Infinity}')
        self.assertEqual(code, 400)
        self.assertEqual(self.service.calls, [])

    def test_negative_infinity_never_reaches_scheduling(self):
        code, _ = self.post('{"number":-Infinity}')
        self.assertEqual(code, 400)
        self.assertEqual(self.service.calls, [])

    def test_top_level_array_denied(self):
        code, _ = self.post('[{"patient":"x"}]')
        self.assertEqual(code, 400)
        self.assertEqual(self.service.calls, [])

    def test_top_level_null_denied(self):
        code, _ = self.post('null')
        self.assertEqual(code, 400)
        self.assertEqual(self.service.calls, [])

    def test_top_level_string_denied(self):
        code, _ = self.post('"patient"')
        self.assertEqual(code, 400)
        self.assertEqual(self.service.calls, [])

    def test_invalid_utf8_and_json_do_not_dispatch(self):
        for invalid in ('{broken', '{"a":}', '{"x": true,}'):
            with self.subTest(invalid=invalid):
                code, _ = self.post(invalid)
                self.assertEqual(code, 400)
        self.assertEqual(self.service.calls, [])

    def test_expired_during_body_processing_denied_before_execute(self):
        clocks = iter([NOW, NOW + timedelta(minutes=1)])
        self.access.issue("clinic-a", role="viewer", now=NOW)
        issued = self.access.issue("clinic-a", role="operator",
                                   ttl_minutes=1, now=NOW)
        alternate = ThreadingHTTPServer(
            ("127.0.0.1", 0),
            make_handler(self.service, self.access, clock=lambda: next(clocks)))
        thread = Thread(target=alternate.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 3)
        self.addCleanup(alternate.server_close)
        self.addCleanup(alternate.shutdown)
        status, _ = self.post(token=issued.secret, server=alternate)
        self.assertEqual(status, 401)
        self.assertEqual(self.service.calls, [])

    def test_revoked_between_first_auth_and_dispatch_denied(self):
        wrapped = RevokingAccess(self.access, self.token.credential_id)
        alternate = ThreadingHTTPServer(
            ("127.0.0.1", 0),
            make_handler(self.service, wrapped, clock=lambda: NOW))
        thread = Thread(target=alternate.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 3)
        self.addCleanup(alternate.server_close)
        self.addCleanup(alternate.shutdown)
        status, response = self.post(server=alternate)
        self.assertEqual(status, 401)
        self.assertEqual(wrapped.calls, 2)
        self.assertEqual(self.service.calls, [])
        self.assertNotIn(self.token.secret, repr(response))

    def test_invalid_token_never_executes(self):
        code, _ = self.post(token="invalid-token")
        self.assertEqual(code, 401)
        self.assertEqual(self.service.calls, [])

    def test_no_secret_in_malformed_json_error(self):
        status, output = self.post('{"patient":"a","patient":"b"}')
        self.assertEqual(status, 400)
        self.assertNotIn(self.token.secret, repr(output))

    def test_direct_decoder_keeps_exact_zero_and_false(self):
        self.assertEqual(_decode_request_json(
            b'{"n":0,"enabled":false}'), {"n":0,"enabled":False})


if __name__ == "__main__":
    unittest.main()
