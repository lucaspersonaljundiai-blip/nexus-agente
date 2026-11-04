"""Private-stage only regression of authenticated supervisor START failures.

Uses the existing synthetic supervisor fixture; never contacts provider/DB.
"""
import unittest
from unittest.mock import patch

from tests import test_operator_supervisor_control as fixture


class StartPhaseDiagnosticTests(unittest.TestCase):
    def setUp(self):
        self.case = fixture.Tests("runTest")
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        self.addCleanup(self.case.control.close)

    def test_failing_builder_has_fixed_stage_and_still_returns_503(self):
        def fail_builder(environ, context):
            raise ValueError("SECRET_EXCEPTION:session=never-log-me")
        self.case.control._builder = fail_builder
        with patch("nexus_adaptacao.operator_supervisor_control.logging.getLogger") as logger:
            result = self.case.call()
        self.assertEqual(result["status"], "503 Service Unavailable")
        self.assertEqual(result["body"], {"error": "supervisor_unavailable"})
        calls = [c.args for c in logger.return_value.warning.call_args_list]
        self.assertIn(("NEXUS_SUPERVISOR_START_REJECT stage=%s", "host_builder"), calls)
        self.assertNotIn("SECRET_EXCEPTION", repr(calls))
        self.assertNotIn("never-log-me", repr(calls))
        self.assertIsNone(self.case.control._host)
        self.assertFalse(self.case.control._starting)

    def test_missing_builder_is_fixed_precondition_and_stays_503(self):
        self.case.control._builder = None
        with patch("nexus_adaptacao.operator_supervisor_control.logging.getLogger") as logger:
            result = self.case.call()
        self.assertEqual(result["status"], "503 Service Unavailable")
        self.assertEqual(result["body"], {"error": "supervisor_unavailable"})
        logger.return_value.warning.assert_called_once_with(
            "NEXUS_SUPERVISOR_START_REJECT stage=precondition")
        self.assertIsNone(self.case.control._host)

    def test_rejected_csrf_remains_403_without_start_phase(self):
        with patch("nexus_adaptacao.operator_supervisor_control.logging.getLogger") as logger:
            result = self.case.call(HTTP_X_CSRF_TOKEN="invalid")
        self.assertEqual(result["status"], "403 Forbidden")
        logger.return_value.warning.assert_not_called()


class StartFenceBoundaryTests(unittest.TestCase):
    def setUp(self):
        from tests import test_operator_supervisor_wsgi as fixture_wsgi
        self.case = fixture_wsgi.Tests("runTest")
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)

    def test_fence_denial_is_private_and_no_dispatch_occurs(self):
        from contextlib import contextmanager

        class DeniedAdmission:
            @contextmanager
            def operation(self, *, kind):
                raise ValueError("SECRET_DATABASE_EXCEPTION")
                yield

        # Compose only once using the existing fully synthetic test fixture.
        self.assertEqual(self.case.call()[0]["status"], "404 Not Found")
        self.case.app._admission = DeniedAdmission()
        with patch("nexus_adaptacao.operator_supervisor_wsgi.logging.getLogger") as logger:
            out, body = self.case.call(
                PATH_INFO="/operator/pilot/supervisor/start",
                REQUEST_METHOD="POST",
                HTTP_ORIGIN="https://fixture.invalid")
        self.assertEqual(out["status"], "503 Service Unavailable")
        self.assertEqual(__import__("json").loads(body), {"error": "pilot_fenced"})
        logger.return_value.warning.assert_called_once_with(
            "NEXUS_SUPERVISOR_START_REJECT stage=%s", "admission_enter")
        self.assertNotIn("SECRET_DATABASE_EXCEPTION", str(logger.return_value.warning.call_args))
        self.assertIsNone(self.case.app._control._host)

    def test_application_boundary_does_not_log_session_values(self):
        self.case.app._worker = None
        with patch("nexus_adaptacao.operator_supervisor_wsgi.logging.getLogger") as logger:
            out, body = self.case.call(
                PATH_INFO="/operator/pilot/supervisor/start", REQUEST_METHOD="POST",
                HTTP_COOKIE="secret-cookie-never-log")
        self.assertEqual(out["status"], "503 Service Unavailable")
        self.assertEqual(__import__("json").loads(body), {"error": "supervisor_unavailable"})
        logger.return_value.warning.assert_called_once_with(
            "NEXUS_SUPERVISOR_START_REJECT stage=application_boundary")
        self.assertNotIn("secret-cookie", str(logger.return_value.warning.call_args))


if __name__ == "__main__":
    unittest.main()
