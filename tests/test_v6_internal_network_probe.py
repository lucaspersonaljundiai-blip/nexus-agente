"""Never connect to Render in unit tests; inject a fake socket."""
import unittest
from unittest.mock import patch
from scripts.v6_internal_network_probe import (
    probe_test_db_network, run_optional_startup_probe,
)


class TestV6InternalNetworkProbe(unittest.TestCase):
    def test_opt_out_does_not_dial_or_emit(self):
        def reject(*args):
            raise AssertionError("disabled probe must not dial")
        self.assertEqual(run_optional_startup_probe(
            {"NEXUS_V6_INTERNAL_TCP_PROBE": "NO"},
            dial=reject, emit=reject), "DISABLED")
        self.assertEqual(run_optional_startup_probe(
            {}, dial=reject, emit=reject), "DISABLED")

    def test_only_exact_enable_value(self):
        self.assertEqual(run_optional_startup_probe(
            {"NEXUS_V6_INTERNAL_TCP_PROBE": "yes"},
            dial=lambda *a: (_ for _ in ()).throw(AssertionError())),
            "DISABLED")

    def test_fixed_test_hostname_no_secrets_no_postgresql_query(self):
        targets = []
        reports = []

        class FakeSocket:
            def close(self):
                targets.append("closed")

        def fake_connect(target, timeout):
            targets.append((target, timeout))
            return FakeSocket()

        self.assertEqual(run_optional_startup_probe(
            {"NEXUS_V6_INTERNAL_TCP_PROBE": "YES"},
            dial=fake_connect,
            emit=lambda *args: reports.append(args)),
            "TCP_REACHABLE_NOT_AUTHENTICATED")
        self.assertEqual(
            targets, [(("dpg-dbqggalbedkc73dhkn30-a", 5432), 2.5), "closed"])
        self.assertEqual(reports[0][0],
                         "NEXUS_V6_INTERNAL_TCP_PROBE result=%s")
        self.assertEqual(reports[0][1],
                         "TCP_REACHABLE_NOT_AUTHENTICATED")

    def test_network_failure_sanitized(self):
        reports = []
        def unavailable(*a):
            raise OSError("secret-host: private port password in error")

        self.assertEqual(run_optional_startup_probe(
            {"NEXUS_V6_INTERNAL_TCP_PROBE": "YES"},
            dial=unavailable,
            emit=lambda *args: reports.append(args)), "NETWORK_UNAVAILABLE")
        self.assertEqual(reports[0][1], "NETWORK_UNAVAILABLE")
        self.assertNotIn("secret", repr(reports))

    def test_probe_never_returns_raw_exception(self):
        self.assertEqual(probe_test_db_network(dial=lambda *a:
                         (_ for _ in ()).throw(RuntimeError("secret"))),
                         "NETWORK_UNAVAILABLE")


if __name__ == "__main__":
    unittest.main()
