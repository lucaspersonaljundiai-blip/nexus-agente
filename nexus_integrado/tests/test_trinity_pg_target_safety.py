"""Safety checks for PostgreSQL opt-in test target selection."""
import unittest
from unittest.mock import patch
import test_trinity_pg_real_optin as target

class PgTargetSafetyTests(unittest.TestCase):
    def test_missing_dsn_rejected(self):
        self.assertFalse(target._disposable_local_dsn(None))
    def test_remote_host_rejected(self):
        if target.psycopg is None:
            self.skipTest("psycopg not installed")
        self.assertFalse(target._disposable_local_dsn(
            "host=prod.example.com dbname=nexus_trinity_disposable_test"))
    def test_local_production_name_rejected(self):
        if target.psycopg is None:
            self.skipTest("psycopg not installed")
        self.assertFalse(target._disposable_local_dsn(
            "host=localhost dbname=nexus_production"))
    def test_explicit_disposable_loopback_allowed(self):
        if target.psycopg is None:
            self.skipTest("psycopg not installed")
        self.assertTrue(target._disposable_local_dsn(
            "host=127.0.0.1 dbname=nexus_trinity_disposable_test"))
    def test_hostaddr_override_rejected(self):
        if target.psycopg is None:
            self.skipTest("psycopg not installed")
        self.assertFalse(target._disposable_local_dsn(
            "host=localhost hostaddr=10.0.0.1 dbname=nexus_trinity_disposable_test"))

if __name__ == "__main__":
    unittest.main()
