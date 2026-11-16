"""No external I/O: verify private probe stays read-only and fail-closed."""
import io
import json
import sys
import types
import unittest
from unittest.mock import patch

from scripts import v6_private_db_probe as probe


class V6PrivateDbProbeTests(unittest.TestCase):
    VALID_TEST_URL = ("postgresql://nexus_v6_runtime:SECRET_PASSWORD@"
                      "dpg-dbqggalbedkc73dhkn30-a/"
                      "nexus_whatsapp_inbox_teste")

    def test_disabled_does_not_connect_or_disclose_secret(self):
        out = io.StringIO()
        with patch.object(probe, "inspect_private_v6_db",
                          side_effect=AssertionError("must not run")):
            code = probe.run(
                environ={"NEXUS_V6_PRIVATE_DATABASE_URL": self.VALID_TEST_URL},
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
                         "NEXUS_V6_PRIVATE_DATABASE_URL": self.VALID_TEST_URL},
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
                         "NEXUS_V6_PRIVATE_DATABASE_URL": self.VALID_TEST_URL},
                connect_factory=lambda: None, output=out)
        self.assertEqual(code, 2)
        self.assertNotIn("SECRET", out.getvalue())
        self.assertFalse(json.loads(out.getvalue())["ready_for_review"])

    def test_only_private_render_database_and_runtime_role_accepted(self):
        accepted = probe.approved_private_test_dsn
        self.assertTrue(accepted(self.VALID_TEST_URL))
        self.assertTrue(accepted(self.VALID_TEST_URL.replace(
            "dpg-dbqggalbedkc73dhkn30-a/",
            "dpg-dbqggalbedkc73dhkn30-a.internal/")))
        for bad in (
            self.VALID_TEST_URL.replace("nexus_v6_runtime",
                                        "nexus_inbox_teste"),
            self.VALID_TEST_URL.replace("dpg-dbqggalbedkc73dhkn30-a",
                                        "external.example.org"),
            self.VALID_TEST_URL.replace("nexus_whatsapp_inbox_teste",
                                        "postgres"),
            self.VALID_TEST_URL + "?options=-c%20role%3Dsuperuser",
            self.VALID_TEST_URL + "#fragment",
            self.VALID_TEST_URL.replace("postgresql://", "file://"),
            "host=dpg-dbqggalbedkc73dhkn30-a dbname=nexus_whatsapp_inbox_teste",
        ):
            with self.subTest(bad=bad.split("@")[-1][:35]):
                self.assertFalse(accepted(bad))

    def test_invalid_private_dsn_does_not_invoke_supplied_connection(self):
        connected = []
        out = io.StringIO()
        code = probe.run(
            environ={"NEXUS_V6_READONLY_PROBE": "YES",
                     "NEXUS_V6_PRIVATE_DATABASE_URL":
                         self.VALID_TEST_URL.replace(
                             "nexus_v6_runtime", "nexus_inbox_teste")},
            connect_factory=lambda: connected.append(True),
            output=out)
        self.assertEqual(code, 2)
        self.assertFalse(connected)
        self.assertNotIn("SECRET_PASSWORD", out.getvalue())

    def test_actual_connector_requires_tls_and_stays_read_only(self):
        connected = []
        def fake_connect(dsn, **opts):
            connected.append((dsn, opts))
            return object()
        fake_psycopg = types.SimpleNamespace(connect=fake_connect)
        with patch.dict(sys.modules, {"psycopg": fake_psycopg}):
            with patch.object(probe, "inspect_private_v6_db",
                              side_effect=lambda factory, **_: (
                                  factory(), {"ready_for_review": False})[1]):
                out = io.StringIO()
                probe.run(
                    environ={"NEXUS_V6_READONLY_PROBE": "YES",
                             "NEXUS_V6_PRIVATE_DATABASE_URL":
                                 self.VALID_TEST_URL},
                    output=out)
        self.assertEqual(len(connected), 1)
        self.assertEqual(connected[0][1]["sslmode"], "require")
        self.assertIs(connected[0][1]["autocommit"], False)
        self.assertEqual(connected[0][1]["connect_timeout"], 5)
        self.assertNotIn("SECRET", out.getvalue())

    def test_explicit_stricter_tls_mode_preserved(self):
        self.assertTrue(probe.approved_private_test_dsn(
            self.VALID_TEST_URL + "?sslmode=verify-full"))
        self.assertFalse(probe.approved_private_test_dsn(
            self.VALID_TEST_URL + "?sslmode=disable"))

    def test_no_dsn_disables_probe_even_if_explicitly_enabled(self):
        out = io.StringIO()
        with patch.object(probe, "inspect_private_v6_db",
                          side_effect=AssertionError("must not run")):
            code = probe.run(environ={"NEXUS_V6_READONLY_PROBE": "YES"},
                             connect_factory=lambda: None, output=out)
        self.assertEqual(code, 2)


if __name__ == "__main__":
    unittest.main()
