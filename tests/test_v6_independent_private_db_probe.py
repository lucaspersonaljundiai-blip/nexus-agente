"""No external I/O: verify private probe stays read-only and fail-closed."""
import io
import json
import unittest
from unittest.mock import patch

from scripts import v6_private_db_probe as probe


class V6PrivateDbProbeTests(unittest.TestCase):
    def test_disabled_does_not_connect_or_disclose_secret(self):
        out = io.StringIO()
        with patch.object(probe, "inspect_private_v6_db",
                          side_effect=AssertionError("must not run")):
            code = probe.run(
                environ={"NEXUS_V6_PRIVATE_DATABASE_URL": "SECRET_DSN"},
                connect_factory=lambda: None, output=out)
        self.assertEqual(code, 2)
        self.assertFalse(json.loads(out.getvalue())["ready_for_review"])
        self.assertNotIn("SECRET", out.getvalue())

    def test_enabled_only_reports_database_flags(self):
        out = io.StringIO()
        values = {key: False for key in probe._KEYS}
        values.update(db_binding_verified=True, schema_present=True,
                      structure_verified=True, permissions_verified=True,
                      least_privilege_verified=True, ready_for_review=True)
        with patch.object(probe, "inspect_private_v6_db",
                          return_value=values) as inspect:
            code = probe.run(
                environ={"NEXUS_V6_READONLY_PROBE": "YES",
                         "NEXUS_V6_PRIVATE_DATABASE_URL": "SECRET_DSN"},
                connect_factory=lambda: None, output=out)
        self.assertEqual(code, 0)
        self.assertEqual(inspect.call_args.kwargs["expected_database"],
                         "nexus_whatsapp_inbox_teste")
        report = json.loads(out.getvalue())
        self.assertTrue(report["ready_for_review"])
        self.assertFalse(report["google_oauth_verified"])
        self.assertFalse(report["meta_delivery_verified"])
        self.assertFalse(report["v6_deployed"])
        self.assertNotIn("SECRET", out.getvalue())

    def test_probe_exception_fail_closed_without_leak(self):
        out = io.StringIO()
        with patch.object(probe, "inspect_private_v6_db",
                          side_effect=RuntimeError("SECRET_PASSWORD")):
            code = probe.run(
                environ={"NEXUS_V6_READONLY_PROBE": "YES",
                         "NEXUS_V6_PRIVATE_DATABASE_URL": "SECRET_DSN"},
                connect_factory=lambda: None, output=out)
        self.assertEqual(code, 2)
        self.assertNotIn("SECRET", out.getvalue())
        self.assertFalse(json.loads(out.getvalue())["ready_for_review"])

    def test_no_dsn_disables_probe_even_if_explicitly_enabled(self):
        out = io.StringIO()
        with patch.object(probe, "inspect_private_v6_db",
                          side_effect=AssertionError("must not run")):
            code = probe.run(environ={"NEXUS_V6_READONLY_PROBE": "YES"},
                             connect_factory=lambda: None, output=out)
        self.assertEqual(code, 2)


if __name__ == "__main__":
    unittest.main()
