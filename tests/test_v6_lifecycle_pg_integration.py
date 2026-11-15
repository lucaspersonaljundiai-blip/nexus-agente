"""PostgreSQL lifecycle checks. Only the disposable GitHub Actions database."""
import os
import unittest
from datetime import datetime, timedelta, timezone

from scripts.v6_pg_lifecycle import V6PgLifecycle

try:
    import psycopg
except ImportError:
    psycopg = None


@unittest.skipUnless(psycopg and os.environ.get("V6_TEST_DATABASE_DSN"),
                     "Disposable CI PostgreSQL required")
class V6LifecycleIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.dsn = os.environ["V6_TEST_DATABASE_DSN"]
        params = psycopg.conninfo.conninfo_to_dict(self.dsn)
        if any(params.get(k) != v for k, v in {
            "host": "localhost", "port": "5432", "dbname": "nexus_v6_ci",
            "user": "nexus_v6_ci",
        }.items()):
            self.fail("Only the disposable CI PostgreSQL is permitted")
        self.connect = lambda: psycopg.connect(self.dsn, autocommit=False,
                                                connect_timeout=5)
        self.run_id = "nia-v6-lifecycle-ci01"
        with self.connect() as conn:
            conn.execute("TRUNCATE nexus_v6_test.bookings, nexus_v6_test.runs")
        self.manager = V6PgLifecycle(self.connect)

    def insert_run(self, *, expired=True):
        now = datetime.now(timezone.utc)
        opens = now - timedelta(minutes=20)
        closes = now - timedelta(minutes=1) if expired else now + timedelta(minutes=20)
        authority = now + timedelta(hours=2)
        with self.connect() as conn:
            conn.execute("""INSERT INTO nexus_v6_test.runs
                (run_id,clinic_id,calendar_id,opens_at,closes_at,authority_until,
                 fence_state,relay_enabled,consent_current,calendar_exclusive)
                VALUES (%s,'ci-clinic','ci-calendar',%s,%s,%s,
                        'RUNNING',TRUE,TRUE,TRUE)""",
                (self.run_id, opens, closes, authority))

    def test_expired_empty_run_closes_atomically(self):
        self.insert_run()
        self.assertTrue(self.manager.expire_once(self.run_id))
        self.assertFalse(self.manager.expire_once(self.run_id))
        self.assertEqual(self.manager.status(self.run_id)["fence_state"], "HOLD")
        self.assertFalse(self.manager.status(self.run_id)["relay_enabled"])
        self.assertTrue(self.manager.close_empty_once(self.run_id))
        self.assertFalse(self.manager.close_empty_once(self.run_id))
        self.assertEqual(self.manager.status(self.run_id)["fence_state"], "CLOSED")

    def test_used_run_remains_held_for_reconciliation(self):
        self.insert_run()
        with self.connect() as conn:
            conn.execute("""INSERT INTO nexus_v6_test.bookings
                (run_id,clinic_id,calendar_id,operation_ref,slot_id,state,
                 write_attempted_at)
                VALUES (%s,'ci-clinic','ci-calendar','ci-op','ci-slot',
                        'WRITE_ATTEMPTED',CLOCK_TIMESTAMP())""", (self.run_id,))
        self.assertTrue(self.manager.expire_once(self.run_id))
        self.assertFalse(self.manager.close_empty_once(self.run_id))
        self.assertEqual(self.manager.status(self.run_id), {
            "fence_state": "HOLD", "relay_enabled": False,
            "booking_count": 1, "unresolved_operations": 1,
        })

    def test_no_premature_expiry(self):
        self.insert_run(expired=False)
        self.assertFalse(self.manager.expire_once(self.run_id))
        self.assertFalse(self.manager.close_empty_once(self.run_id))
        self.assertEqual(self.manager.status(self.run_id)["fence_state"], "RUNNING")


if __name__ == "__main__":
    unittest.main()
