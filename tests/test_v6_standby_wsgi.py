"""V6 standby must never expose operations or accept WhatsApp payloads."""
import io
import unittest
from scripts.v6_standby_wsgi import application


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

    def test_head_has_no_body(self):
        self.assertEqual(call("HEAD", "/healthz")["body"], b"")
        self.assertEqual(call("HEAD", "/readyz")["body"], b"")


if __name__ == "__main__":
    unittest.main()
