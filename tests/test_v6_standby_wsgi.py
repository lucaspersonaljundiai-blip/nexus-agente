"""V6 standby must never expose operations or accept WhatsApp payloads."""
import io
import unittest
from scripts.v6_standby_wsgi import application, run_optional_private_db_metadata_probe


def call(method, path, body=b""):
    result = {}
    def start(status, headers):
        result["status"] = status
        result["headers"] = dict(headers)
    env = {
        "REQUEST_METHOD": method, "PATH_INFO": path,
        "wsgi.input": io.BytesIO(body), "CONTENT_LENGTH": str(len(body)),
    }
    result["body"] = b"".join(application(env, start))
    return result


class V6StandbyTests(unittest.TestCase):
    def test_health_is_liveness_only(self):
        r = call("GET", "/healthz")
        self.assertTrue(r["status"].startswith("200 "))
        self.assertIn(b"NOT_READY", r["body"])

    def test_readiness_fails_closed(self):
        self.assertTrue(call("GET", "/readyz")["status"].startswith("503 "))

    def test_webhook_always_refuses_without_reading_body(self):
        for method in ("GET", "POST", "HEAD"):
            r = call(method, "/webhooks/whatsapp", b"private patient content")
            self.assertTrue(r["status"].startswith("503 "))
            self.assertNotIn(b"patient", r["body"])
            self.assertNotIn(b"private", r["body"])

    def test_no_admin_or_booking_routes(self):
        for path in ("/admin/start", "/v6/start", "/events",
                     "/book", "/oauth", "/debug", "/"):
            self.assertTrue(call("POST", path)["status"].startswith("404 "))

    def test_no_info_leaks_or_caching(self):
        r = call("GET", "/readyz")
        self.assertEqual(r["headers"]["Cache-Control"], "no-store")
        self.assertEqual(r["headers"]["X-Content-Type-Options"], "nosniff")

    def test_private_database_startup_probe_disabled_by_default(self):
        called = []
        def forbidden(**kwargs):
            called.append(True)
            raise AssertionError("Private DB must not be touched")
        result = run_optional_private_db_metadata_probe(
            environment={}, runner=forbidden)
        self.assertEqual(result, "DISABLED")
        self.assertEqual(called, [])

    def test_private_probe_logs_only_sanitized_status(self):
        lines = []
        secret = "SENSITIVE_DATABASE_PASSWORD"
        def fake_probe(*, environ, output):
            output.write(secret + "\\n")
            return 0
        result = run_optional_private_db_metadata_probe(
            environment={"NEXUS_V6_READONLY_PROBE": "YES",
                         "NEXUS_V6_PRIVATE_DATABASE_URL": secret},
            runner=fake_probe,
            emit=lambda fmt, value: lines.append(fmt % value))
        self.assertEqual(result, "DB_STRUCTURE_READY_NOT_OPERATIONAL")
        self.assertEqual(len(lines), 1)
        self.assertNotIn(secret, repr(lines))
        self.assertEqual(call("GET", "/readyz")["status"].split()[0], "503")

    def test_failed_database_probe_keeps_webhook_closed(self):
        lines = []
        result = run_optional_private_db_metadata_probe(
            environment={"NEXUS_V6_READONLY_PROBE": "YES"},
            runner=lambda **kw: 2,
            emit=lambda fmt, value: lines.append(fmt % value))
        self.assertEqual(result, "DB_PROBE_DENIED_OR_INCOMPLETE")
        self.assertEqual(call("GET", "/webhooks/whatsapp")["status"].split()[0],
                         "503")
        self.assertNotIn("dsn", repr(lines).lower())

    def test_head_has_no_body(self):
        self.assertEqual(call("HEAD", "/healthz")["body"], b"")
        self.assertEqual(call("HEAD", "/readyz")["body"], b"")


if __name__ == "__main__":
    unittest.main()
