"""Contract tests: supervisor panel private 403 stages without logging secrets."""
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from nexus_adaptacao.google_oauth_backend_http import OperatorContext
from nexus_adaptacao.operator_supervisor_wsgi import _page


class _Control:
    _origin = "https://example.test"
    def __init__(self, context=None, resolver_error=False, narrow_error=False):
        self.context = context
        self.resolver_error = resolver_error
        self.narrow_error = narrow_error
    def _resolver(self, environ):
        if self.resolver_error:
            raise ValueError("SENSITIVE_RESOLVER_EXCEPTION")
        return self.context
    def _narrow(self, environ):
        if self.narrow_error:
            raise ValueError("SENSITIVE_NARROW_EXCEPTION")
        return {"HTTP_COOKIE": "SENSITIVE_COOKIE"}


def _context():
    return OperatorContext(
        session_id="a" * 32, operator_id="operator", clinic_id="clinic",
        calendar_id="calendar", expected_google_account="hidden@example.test",
        csrf_token="b" * 32,
        expires_at=datetime.now(timezone.utc) + timedelta(minutes=5),
    )


class SupervisorPanelRejectTests(unittest.TestCase):
    def setUp(self):
        self.environ = {
            "REQUEST_METHOD": "GET", "QUERY_STRING": "",
            "wsgi.url_scheme": "https", "HTTP_HOST": "example.test",
            "HTTP_COOKIE": "SENSITIVE_COOKIE",
        }

    def _call(self, control, environ):
        recorded = []
        with patch("nexus_adaptacao.operator_supervisor_wsgi.logging.getLogger") as log:
            response = b"".join(_page(control, environ,
                lambda status, headers: recorded.append((status, headers))))
        return recorded[0][0], response, log

    def test_each_denial_is_fixed_and_does_not_log_secret(self):
        cases = [
            ("request_boundary", _Control(_context()), self.environ | {"QUERY_STRING": "secret=SECRET_QUERY"}),
            ("session_resolution", _Control(_context(), resolver_error=True), self.environ),
            ("context_type", _Control(None), self.environ),
            ("cookie_narrowing", _Control(_context(), narrow_error=True), self.environ),
        ]
        for stage, control, environ in cases:
            with self.subTest(stage=stage):
                status, body, log = self._call(control, environ)
                self.assertEqual(status, "403 Forbidden")
                self.assertIn(b"operator_required", body)
                self.assertNotIn(stage.encode(), body)
                self.assertEqual(log.return_value.warning.call_count, 1)
                self.assertEqual(
                    log.return_value.warning.call_args.args,
                    ("NEXUS_SUPERVISOR_PANEL_REJECT stage=" + stage,),
                )
                self.assertNotIn("SENSITIVE", str(log.return_value.warning.call_args))
                self.assertNotIn("SECRET_QUERY", body.decode())

    def test_authorized_panel_still_renders(self):
        status, body, log = self._call(_Control(_context()), self.environ)
        self.assertEqual(status, "200 OK")
        self.assertIn(b"Supervisor NEXUS", body)
        log.return_value.warning.assert_not_called()


if __name__ == "__main__":
    unittest.main()
