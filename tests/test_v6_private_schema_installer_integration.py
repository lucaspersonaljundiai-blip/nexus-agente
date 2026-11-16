"""Test one-shot V6 bootstrap ONLY on disposable GitHub Actions Postgres.

No Render secrets, network-to-Render, live Google or Meta calls.
"""
import contextlib
import io
import os
import secrets
import unittest

from scripts import v6_private_schema_installer as installer

try:
    import psycopg
except ImportError:
    psycopg = None


@unittest.skipUnless(psycopg and os.environ.get("V6_TEST_DATABASE_DSN"),
                     "Disposable PostgreSQL CI required")
class V6PrivateSchemaInstallerIntegration(unittest.TestCase):
    def test_sole_install_transaction_and_replay_denial(self):
        dsn = os.environ["V6_TEST_DATABASE_DSN"]
        parts = psycopg.conninfo.conninfo_to_dict(dsn)
        expected = dict(host="localhost", port="5432",
                        dbname="nexus_v6_ci", user="nexus_v6_ci")
        for key, val in expected.items():
            self.assertEqual(parts.get(key), val,
                             "Do not run schema installer outside CI")
        connect = lambda: psycopg.connect(
            dsn, autocommit=False, connect_timeout=5)
        schema, grants = installer.reviewed_sql_files()
        self.assertEqual(len(installer.approved_manifest_digest(
            schema, grants)), 64)
        with connect() as conn:
            row = conn.execute(
                "SELECT to_regnamespace('nexus_v6_test') IS NULL").fetchone()
            self.assertEqual(row, (True,),
                             "CI must install in a fresh database")
        with self.assertRaises(installer.V6InstallDenied):
            installer.install_atomically(
                connect, expected_database="wrong-database",
                expected_owner="nexus_v6_ci",
                schema=schema.decode(), grants=grants.decode())
        with connect() as conn:
            self.assertEqual(conn.execute(
                "SELECT to_regnamespace('nexus_v6_test') IS NULL"
            ).fetchone(), (True,))
        # A NOLOGIN fixture can pass SET ROLE and privilege checks but
        # cannot authenticate over a dedicated private runtime connection.
        # Reject it before any schema is created, then restore LOGIN and
        # verify the normal one-shot installation still succeeds.
        with connect() as conn:
            conn.execute("ALTER ROLE nexus_v6_runtime NOLOGIN")
        with self.assertRaises(installer.V6InstallDenied):
            installer.install_atomically(
                connect, expected_database="nexus_v6_ci",
                expected_owner="nexus_v6_ci",
                schema=schema.decode(), grants=grants.decode())
        with connect() as conn:
            self.assertEqual(conn.execute(
                "SELECT to_regnamespace('nexus_v6_test') IS NULL"
            ).fetchone(), (True,))
            conn.execute("ALTER ROLE nexus_v6_runtime LOGIN")
        # A dedicated runtime must not be allowed to SET ROLE or inherit
        # another group's permissions, even if its own attributes are safe.
        # Exercise both membership options on disposable PostgreSQL 18.
        with connect() as conn:
            conn.execute("CREATE ROLE nexus_v6_ci_group NOLOGIN")
        try:
            for options in ("INHERIT TRUE, SET FALSE",
                            "INHERIT FALSE, SET TRUE"):
                with connect() as conn:
                    conn.execute("GRANT nexus_v6_ci_group TO "
                                 "nexus_v6_runtime WITH " + options)
                with self.assertRaises(installer.V6InstallDenied):
                    installer.install_atomically(
                        connect, expected_database="nexus_v6_ci",
                        expected_owner="nexus_v6_ci",
                        schema=schema.decode(), grants=grants.decode())
                with connect() as conn:
                    self.assertEqual(conn.execute(
                        "SELECT to_regnamespace('nexus_v6_test') IS NULL"
                    ).fetchone(), (True,))
                    conn.execute("REVOKE nexus_v6_ci_group FROM "
                                 "nexus_v6_runtime")
        finally:
            with connect() as conn:
                conn.execute("REVOKE nexus_v6_ci_group FROM "
                             "nexus_v6_runtime")
                conn.execute("DROP ROLE nexus_v6_ci_group")
        self.assertTrue(installer.install_atomically(
            connect, expected_database="nexus_v6_ci",
            expected_owner="nexus_v6_ci",
            schema=schema.decode(), grants=grants.decode()))
        from scripts.v6_private_db_readiness import inspect_private_v6_db
        # SET ROLE can prove privileges without proving that the runtime
        # identity can authenticate. Exercise an actual TCP/SCRAM login
        # with a generated password on disposable CI PostgreSQL ONLY.
        from psycopg import sql
        password = secrets.token_urlsafe(32)
        with connect() as conn:
            conn.execute(sql.SQL(
                "ALTER ROLE nexus_v6_runtime PASSWORD {}"
            ).format(sql.Literal(password)))
        try:
            def runtime():
                return psycopg.connect(
                    host="localhost", port=5432, dbname="nexus_v6_ci",
                    user="nexus_v6_runtime", password=password,
                    autocommit=False, connect_timeout=5)
            try:
                with runtime() as conn:
                    self.assertEqual(conn.execute(
                        "SELECT current_user, session_user"
                    ).fetchone(), ("nexus_v6_runtime", "nexus_v6_runtime"))
            except psycopg.OperationalError:
                self.fail("Disposable runtime LOGIN failed without exposing credentials")
            report = inspect_private_v6_db(
                runtime, expected_database="nexus_v6_ci")
        finally:
            # Test database is ephemeral; clear even this synthetic password
            # before the remaining integration tests exercise SET ROLE.
            with connect() as conn:
                conn.execute("ALTER ROLE nexus_v6_runtime PASSWORD NULL")
        self.assertTrue(report["ready_for_review"], report)
        self.assertFalse(report["google_oauth_verified"])
        self.assertFalse(report["meta_delivery_verified"])
        with self.assertRaises(installer.V6InstallDenied):
            installer.install_atomically(
                connect, expected_database="nexus_v6_ci",
                expected_owner="nexus_v6_ci",
                schema=schema.decode(), grants=grants.decode())
        with connect() as conn:
            self.assertEqual(conn.execute(
                "SELECT count(*) FROM pg_class c JOIN pg_namespace n "
                "ON n.oid=c.relnamespace WHERE n.nspname='nexus_v6_test' "
                "AND c.relkind='r'").fetchone(), (5,))

    def test_cli_refuses_nonprivate_settings_before_import_or_sql(self):
        valid = ("postgresql://nexus_inbox_teste:ci-fabricated-password@"
                 "dpg-dbqggalbedkc73dhkn30-a/"
                 "nexus_whatsapp_inbox_teste?sslmode=require")
        self.assertTrue(installer.approved_admin_dsn(valid))
        for bad in (
            valid.replace("nexus_inbox_teste", "nexus_v6_runtime"),
            valid.replace("dpg-dbqggalbedkc73dhkn30-a", "localhost"),
            valid.replace("nexus_whatsapp_inbox_teste", "postgres"),
            valid+"#debug",
            valid+"\\n",
            valid+"?options=-c%20role=superuser",
        ):
            self.assertFalse(installer.approved_admin_dsn(bad))
        stream = io.StringIO()
        with contextlib.redirect_stdout(stream):
            result = installer.main({
                "NEXUS_V6_PRIVATE_SCHEMA_INSTALL": "YES",
                "NEXUS_V6_MIGRATION_ADMIN_DSN": valid,
                "NEXUS_V6_REVIEWED_SQL_SHA256": "0"*64,
            })
        self.assertEqual(result, 2)
        self.assertEqual(stream.getvalue().strip(),
                         "V6_PRIVATE_SCHEMA_DENIED")
        self.assertNotIn("password", stream.getvalue())


if __name__ == "__main__":
    unittest.main()
