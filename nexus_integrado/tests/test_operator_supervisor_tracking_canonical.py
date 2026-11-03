"""Regression: only a bounded tracking query is canonicalized on supervisor GET."""
import unittest
from unittest.mock import Mock
from nexus_adaptacao.operator_supervisor_wsgi import _page, PAGE

class TrackingOnlySupervisorPanel(unittest.TestCase):
    def setUp(self):
        self.control = Mock()
        self.control._origin = "https://example.test"
        self.control._resolver.side_effect = AssertionError("resolver must not run on redirect")
        self.base = {
            "REQUEST_METHOD": "GET",
            "wsgi.url_scheme": "https",
            "HTTP_HOST": "example.test",
        }

    def run_request(self, **changes):
        environ = dict(self.base, **changes)
        responses = []
        body = b"".join(_page(self.control, environ,
            lambda status, headers: responses.append((status, dict(headers)))))
        return responses[0][0], responses[0][1], body

    def test_tracking_only_redirect_is_canonical_and_unauthenticated(self):
        status, headers, body = self.run_request(QUERY_STRING="utm_source=chatgpt")
        self.assertEqual(status, "303 See Other")
        self.assertEqual(headers["Location"], PAGE)
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertEqual(headers["Referrer-Policy"], "no-referrer")
        self.assertEqual(body, b"")
        self.control._resolver.assert_not_called()

    def test_unexpected_or_unsafe_queries_stay_rejected(self):
        for query in ("code=secret", "utm_source=chatgpt&code=secret",
                      "utm_source=x&utm_source=y", "utm_source=", "utm_source=a%2Fb",
                      "utm_source=" + "a" * 81, "utm_source=x;state=secret",
                      "state=secret", "utm_medium=chatgpt"):
            with self.subTest(query=query.split("=")[0]):
                status, headers, body = self.run_request(QUERY_STRING=query)
                self.assertEqual(status, "403 Forbidden")
                self.assertIn(b"operator_required", body)
                self.assertNotIn("Location", headers)
        self.control._resolver.assert_not_called()

    def test_origin_method_and_host_mismatch_stay_rejected(self):
        for change in ({"REQUEST_METHOD": "POST"}, {"wsgi.url_scheme": "http"},
                       {"HTTP_HOST": "evil.test"}):
            with self.subTest(change=change):
                status, headers, body = self.run_request(QUERY_STRING="utm_source=chatgpt", **change)
                self.assertEqual(status, "403 Forbidden")
                self.assertNotIn("Location", headers)
                self.assertIn(b"operator_required", body)
        self.control._resolver.assert_not_called()

if __name__ == "__main__":
    unittest.main()
