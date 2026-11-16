"""Read-only probe against the exact disposable GitHub Actions Postgres.

Never use Render/production credentials in these fixtures.
"""
import os
import secrets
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
        # Authenticate over TCP as the actual restricted runtime role.
        # SET ROLE alone is insufficient to establish session provenance.
        from psycopg import sql
        self._runtime_password = secrets.token_urlsafe(32)
        with self.connect() as conn:
            conn.execute(sql.SQL(
                "ALTER ROLE nexus_v6_runtime PASSWORD {}"
            ).format(sql.Literal(self._runtime_password)))
        self.connect_runtime = lambda: psycopg.connect(
            host="localhost", port=5432, dbname="nexus_v6_ci",
            user="nexus_v6_runtime", password=self._runtime_password,
            autocommit=False, connect_timeout=5)

    def tearDown(self):
        # Disposable CI only: never persist synthetic login credentials.
        with self.connect() as conn:
            conn.execute("ALTER ROLE nexus_v6_runtime PASSWORD NULL")

    def test_reject_set_role_without_direct_runtime_authentication(self):
        def owner_using_set_role():
            return psycopg.connect(
                os.environ["V6_TEST_DATABASE_DSN"],
                autocommit=False, connect_timeout=5,
                options="-c role=nexus_v6_runtime")
        with owner_using_set_role() as conn:
            self.assertEqual(conn.execute(
                "SELECT current_user, session_user").fetchone(),
                ("nexus_v6_runtime", "nexus_v6_ci"))
        report = inspect_private_v6_db(
            owner_using_set_role, expected_database="nexus_v6_ci")
        self.assertFalse(report["db_binding_verified"])
        self.assertFalse(report["ready_for_review"])

    def test_reject_database_owner_session(self):
        report = inspect_private_v6_db(
            self.connect, expected_database="nexus_v6_ci")
        self.assertFalse(report["db_binding_verified"])
        self.assertFalse(report["ready_for_review"])

    def test_schema_and_permissions_present_after_ci_migration(self):
        report = inspect_private_v6_db(
            self.connect_runtime, expected_database="nexus_v6_ci")
        self.assertTrue(report["db_binding_verified"])
        self.assertTrue(report["schema_present"])
        self.assertTrue(report["structure_verified"])
        self.assertTrue(report["permissions_verified"])
        self.assertTrue(report["least_privilege_verified"])
        self.assertTrue(report["ready_for_review"])
        with self.connect_runtime() as conn:
            cur = conn.execute("""SELECT * FROM
                nexus_v6_test.locked_run_state('nia-v6-nonexistent-ci')""")
            self.assertEqual(cur.fetchall(), [])
        self.assertFalse(report["google_oauth_verified"])
        self.assertFalse(report["meta_delivery_verified"])
        self.assertFalse(report["v6_deployed"])
        with self.connect_runtime() as conn:
            row = conn.execute("""SELECT current_user,
                has_schema_privilege(current_user, 'nexus_v6_test', 'CREATE'),
                has_table_privilege(current_user, 'nexus_v6_test.runs', 'DELETE'),
                has_table_privilege(current_user, 'nexus_v6_test.runs', 'INSERT'),
                has_table_privilege(current_user, 'nexus_v6_test.runs', 'UPDATE')""").fetchone()
        self.assertEqual(row[0], "nexus_v6_runtime")
        self.assertFalse(row[1], "runtime must not CREATE in the schema")
        self.assertFalse(row[2], "runtime must not DELETE run records")
        self.assertFalse(row[3], "runtime must not manufacture test runs")
        self.assertFalse(row[4], "runtime must not forge consent/START flags")

    def test_fifth_future_table_never_inherits_permissions(self):
        # Destructive fixtures are allowed only in the CI database whose
        # host/name/user were checked in setUp; no Render credentials are used.
        with self.connect() as conn:
            conn.execute("""CREATE TABLE nexus_v6_test.audit_private_future
                           (audit_id TEXT PRIMARY KEY)""")
        try:
            with self.connect_runtime() as conn:
                rights = conn.execute("""SELECT
                    has_table_privilege(current_user,
                        'nexus_v6_test.audit_private_future', 'SELECT'),
                    has_table_privilege(current_user,
                        'nexus_v6_test.audit_private_future', 'INSERT'),
                    has_table_privilege(current_user,
                        'nexus_v6_test.audit_private_future', 'UPDATE')
                    """).fetchone()
            self.assertEqual(rights, (False, False, False),
                             "Never auto-grant a future audit table")
            # An inaccessible fifth table does not invent extra privileges.
            self.assertTrue(inspect_private_v6_db(
                self.connect_runtime,
                expected_database="nexus_v6_ci")["ready_for_review"])
            with self.connect() as conn:
                conn.execute("""GRANT SELECT ON nexus_v6_test.audit_private_future
                             TO nexus_v6_runtime""")
            report = inspect_private_v6_db(
                self.connect_runtime, expected_database="nexus_v6_ci")
            self.assertFalse(report["ready_for_review"],
                             "Probe must reject an accessible unlisted table")
            self.assertFalse(report["least_privilege_verified"])
        finally:
            with self.connect() as conn:
                conn.execute("DROP TABLE nexus_v6_test.audit_private_future")

    def test_default_grant_on_future_tables_fails_closed(self):
        with self.connect() as conn:
            conn.execute("""ALTER DEFAULT PRIVILEGES
                IN SCHEMA nexus_v6_test GRANT SELECT, INSERT, UPDATE
                ON TABLES TO nexus_v6_runtime""")
        try:
            report = inspect_private_v6_db(
                self.connect_runtime, expected_database="nexus_v6_ci")
            self.assertFalse(report["ready_for_review"],
                             "A latent default grant cannot pass readiness")
            self.assertFalse(report["least_privilege_verified"])
        finally:
            with self.connect() as conn:
                conn.execute("""ALTER DEFAULT PRIVILEGES
                    IN SCHEMA nexus_v6_test REVOKE SELECT, INSERT, UPDATE
                    ON TABLES FROM nexus_v6_runtime""")
        self.assertTrue(inspect_private_v6_db(
            self.connect_runtime, expected_database="nexus_v6_ci")[
                "ready_for_review"])

    def test_global_default_grant_fails_closed(self):
        # PostgreSQL global defaclnamespace=0 applies in ALL schemas.
        # A schema-filtered JOIN silently omits it; this is a regression
        # test against that bypass, on the disposable CI DB only.
        with self.connect() as conn:
            conn.execute("""ALTER DEFAULT PRIVILEGES
                GRANT SELECT ON TABLES TO nexus_v6_runtime""")
        try:
            report = inspect_private_v6_db(
                self.connect_runtime, expected_database="nexus_v6_ci")
            self.assertTrue(report["structure_verified"])
            self.assertTrue(report["permissions_verified"])
            self.assertFalse(report["least_privilege_verified"])
            self.assertFalse(report["ready_for_review"])
        finally:
            with self.connect() as conn:
                conn.execute("""ALTER DEFAULT PRIVILEGES
                    REVOKE SELECT ON TABLES FROM nexus_v6_runtime""")
        self.assertTrue(inspect_private_v6_db(
            self.connect_runtime, expected_database="nexus_v6_ci")[
                "ready_for_review"])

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
