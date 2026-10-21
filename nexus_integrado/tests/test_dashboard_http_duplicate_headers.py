"""Real localhost HTTP regression for the read-only NEXUS demo dashboard.

Two fictional tenants and a fake store. No real patient, network provider,
Google/WhatsApp call, billing or production endpoint.
"""
from datetime import datetime, timezone
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
from threading import Thread
import tempfile
import unittest

from authenticated_server import make_handler
from nexus_adaptacao.access import AccessStore


class FakeStore:
    def __init__(self):
        self.calls = []

    def specialties(self, *, clinic_id):
        self.calls.append(("specialties", clinic_id))
        return ["Fictitious"]

    def report(self, *, clinic_id, end, days, specialty):
        self.calls.append(("report", clinic_id))
        return {"clinic_id": clinic_id, "demo_only": True,
                "new_bookings": 0, "google_written": False}


class DuplicateHeadersDashboardTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.access = AccessStore(Path(tmp.name) / "access.sqlite")
        self.a = self.access.issue("clinic-a", role="viewer")
        self.b = self.access.issue("clinic-b", role="clinic_admin")
        self.store = FakeStore()
        self.server = ThreadingHTTPServer(
            ("127.0.0.1", 0), make_handler(self.store, self.access))
        thread = Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 3)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def call(self, *, path="/api/whoami", headers=(), token=None,
             method="GET", drop=()):
        conn = HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        conn.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
        base = [
            ("Host", f"127.0.0.1:{self.server.server_port}"),
            ("Authorization", "Bearer " + (self.a.secret if token is None else token)),
        ]
        for key, value in base:
            if key not in drop:
                conn.putheader(key, value)
        for key, value in headers:
            conn.putheader(key, value)
        conn.endheaders()
        response = conn.getresponse()
        status = response.status
        raw = response.read()
        conn.close()
        return status, json.loads(raw)

    def test_01_normal_authenticated_read_of_own_clinic(self):
        status, response = self.call()
        self.assertEqual(status, 200)
        self.assertEqual(response["clinic_id"], "clinic-a")

    def test_02_second_tenant_reads_only_second_tenant(self):
        status, response = self.call(token=self.b.secret)
        self.assertEqual(status, 200)
        self.assertEqual(response["clinic_id"], "clinic-b")
        self.assertNotIn("clinic-a", repr(response))

    def test_03_duplicate_host_even_if_identical_denied(self):
        status, _ = self.call(headers=[
            ("Host", f"127.0.0.1:{self.server.server_port}")])
        self.assertEqual(status, 403)

    def test_04_duplicate_conflicting_host_denied(self):
        status, _ = self.call(headers=[("Host", "malicious.example")])
        self.assertEqual(status, 403)

    def test_05_duplicate_origin_even_if_identical_denied(self):
        origin = f"http://127.0.0.1:{self.server.server_port}"
        status, _ = self.call(headers=[("Origin", origin),("Origin", origin)])
        self.assertEqual(status, 403)

    def test_06_duplicate_conflicting_origin_denied(self):
        origin = f"http://127.0.0.1:{self.server.server_port}"
        status, _ = self.call(headers=[
            ("Origin", origin),("Origin", "https://malicious.example")])
        self.assertEqual(status, 403)

    def test_07_duplicate_authorization_same_token_denied(self):
        status, _ = self.call(headers=[
            ("Authorization", "Bearer " + self.a.secret)])
        self.assertEqual(status, 401)

    def test_08_duplicate_authorization_cross_tenant_denied(self):
        status, response = self.call(headers=[
            ("Authorization", "Bearer " + self.b.secret)])
        self.assertEqual(status, 401)
        self.assertNotIn("clinic-b", repr(response))
        self.assertNotIn("clinic-a", repr(response))

    def test_09_valid_single_local_origin_allowed(self):
        status, response = self.call(headers=[
            ("Origin", f"http://127.0.0.1:{self.server.server_port}")])
        self.assertEqual(status, 200)
        self.assertEqual(response["clinic_id"], "clinic-a")

    def test_10_missing_host_denied(self):
        self.assertEqual(self.call(drop=("Host",))[0], 403)

    def test_11_missing_authorization_denied(self):
        self.assertEqual(self.call(drop=("Authorization",))[0], 401)

    def test_12_different_tenant_cannot_inject_clinic_query(self):
        status, _ = self.call(path="/api/report?clinic_id=clinic-b")
        self.assertEqual(status, 403)
        self.assertEqual(self.store.calls, [])

    def test_13_dup_auth_must_not_query_store(self):
        status, _ = self.call(path="/api/meta", headers=[
            ("Authorization", "Bearer " + self.b.secret)])
        self.assertEqual(status, 401)
        self.assertEqual(self.store.calls, [])

    def test_14_dup_host_must_not_query_store(self):
        status, _ = self.call(path="/api/report", headers=[
            ("Host", "attacker.example")])
        self.assertEqual(status, 403)
        self.assertEqual(self.store.calls, [])

    def test_15_normal_report_is_scoped_by_authenticated_tenant(self):
        status, report = self.call(path="/api/report")
        self.assertEqual(status, 200)
        self.assertEqual(report["clinic_id"], "clinic-a")
        self.assertEqual(self.store.calls[-1],("report","clinic-a"))

    def test_16_token_not_reflected_in_denial(self):
        status, response = self.call(headers=[
            ("Authorization", "Bearer " + self.a.secret)])
        self.assertEqual(status, 401)
        self.assertNotIn(self.a.secret,repr(response))


if __name__ == "__main__":
    unittest.main()
