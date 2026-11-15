"""Read-only probe against the exact disposable GitHub Actions Postgres.

Never use Render/production credentials in these fixtures.
"""
import os
import unittest
from scripts.v6_private_db_readiness import inspect_private_v6_db

try:
    import psycopg
except ImportError:
    psycopg = None


@unittest.skipUnless(psycopg and os.getenv("V6_TEST_DATABASE_DSN"),
                     "Disposable PostgreSQL CI required")
class V6ReadinessIntegrationTests(unittest.TestCase):
    def setUp(self):
        dsn = os.environ["V6_TEST_DATABASE_DSN"]
        params = psycopg.conninfo.conninfo_to_dict(dsn)
        expected = dict(host="localhost", port="5432",
                        dbname="nexus_v6_ci", user="nexus_v6_ci")
        if any(params.get(key) != value for key, value in expected.items()):
            self.fail("Only the exact disposable CI database is permitted")
        self.connect = lambda: psycopg.connect(
            dsn, autocommit=False, connect_timeout=5)
        # Run the probe as the dedicated least-privilege role, not the
        # database owner used only to create disposable CI fixtures.
        self.connect_runtime = lambda: psycopg.connect(
            dsn, autocommit=False, connect_timeout=5,
            options="-c role=nexus_v6_runtime")

    def test_schema_and_permissions_present_after_ci_migration(self):
        report = inspect_private_v6_db(
            self.connect_runtime, expected_database="nexus_v6_ci")
        self.assertTrue(report["db_binding_verified"])
        self.assertTrue(report["schema_present"])
        self.assertTrue(report["structure_verified"])
        self.assertTrue(report["permissions_verified"])
        self.assertTrue(report["least_privilege_verified"])
        self.assertTrue(report["ready_for_review"])
        self.assertFalse(report["google_oauth_verified"])
        self.assertFalse(report["meta_delivery_verified"])
        self.assertFalse(report["v6_deployed"])
        with self.connect_runtime() as conn:
            row = conn.execute("""SELECT current_user,
                has_schema_privilege(current_user, 'nexus_v6_test', 'CREATE'),
                has_table_privilege(current_user, 'nexus_v6_test.runs', 'DELETE')""").fetchone()
        self.assertEqual(row[0], "nexus_v6_runtime")
        self.assertFalse(row[1], "runtime must not CREATE in the schema")
        self.assertFalse(row[2], "runtime must not DELETE run records")

    def test_wrong_database_fails_closed(self):
        report = inspect_private_v6_db(
            self.connect, expected_database="unrelated_database")
        self.assertFalse(report["db_binding_verified"])
        self.assertFalse(report["ready_for_review"])

    def test_missing_connection_fails_closed(self):
        report = inspect_private_v6_db(
            lambda: (_ for _ in ()).throw(RuntimeError("secret error")),
            expected_database="nexus_v6_ci")
        self.assertFalse(report["ready_for_review"])
        self.assertNotIn("secret", repr(report))

    def test_no_autocommit(self):
        def open_autocommit():
            return psycopg.connect(
                os.environ["V6_TEST_DATABASE_DSN"],
                autocommit=True, connect_timeout=5)
        report = inspect_private_v6_db(
            open_autocommit, expected_database="nexus_v6_ci")
        self.assertFalse(report["ready_for_review"])


if __name__ == "__main__":
    unittest.main()
