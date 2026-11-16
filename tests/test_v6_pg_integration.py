"""Integration checks against the disposable PostgreSQL service in GitHub CI.

Never point V6_TEST_DATABASE_DSN at any persistent Render/customer database.
The migration is applied by the dedicated CI workflow, not by this test file.
"""
import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

from scripts.v6_independent_booking import Request
from scripts.v6_pg_ledger import V6PgStore

try:
    import psycopg
except ImportError:
    psycopg = None


@unittest.skipUnless(psycopg and os.environ.get("V6_TEST_DATABASE_DSN"),
                     "Disposable PostgreSQL test database required")
class V6PostgresIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.dsn = os.environ["V6_TEST_DATABASE_DSN"]
        # Fail rather than silently running these destructive fixtures against
        # any other host, database, or account. The CI database is throwaway.
        expected = {
            "host": "localhost",
            "port": "5432",
            "dbname": "nexus_v6_ci",
            "user": "nexus_v6_ci",
        }
        params = psycopg.conninfo.conninfo_to_dict(self.dsn)
        if any(params.get(key) != value for key, value in expected.items()):
            self.fail("V6 PostgreSQL integration tests require the exact disposable CI database")
        self.connect = lambda: psycopg.connect(self.dsn, autocommit=False,
                                                connect_timeout=5)
        self.connect_runtime = lambda: psycopg.connect(
            self.dsn, autocommit=False, connect_timeout=5,
            options="-c role=nexus_v6_runtime")
        self.req = Request("nia-v6-ci-test01", "ci-clinic", "op-01", "ci-slot-01")
        self.calendar_id = "ci-calendar-test"
        with self.connect() as conn:
            # This schema exists only in an ephemeral GitHub Actions postgres
            # container. Never run TRUNCATE against Render.
            conn.execute("TRUNCATE nexus_v6_test.outbound_attempts, nexus_v6_test.offers, nexus_v6_test.leases, nexus_v6_test.bookings, nexus_v6_test.runs")
            now = datetime.now(timezone.utc)
            conn.execute("""INSERT INTO nexus_v6_test.runs
                (run_id,clinic_id,calendar_id,opens_at,closes_at,
                 authority_until,fence_state,relay_enabled,consent_current,
                 calendar_exclusive)
                VALUES (%s,%s,%s,%s,%s,%s,'RUNNING',TRUE,TRUE,TRUE)""",
                (self.req.run_id, self.req.clinic_id, self.calendar_id,
                 now-timedelta(minutes=1), now+timedelta(minutes=30),
                 now+timedelta(hours=2)))
        self.store = V6PgStore(self.connect_runtime, run_id=self.req.run_id,
                               clinic_id=self.req.clinic_id,
                               calendar_id=self.calendar_id)

    def test_one_attempt_and_confirmation(self):
        self.assertTrue(self.store.authorize_under_lock(self.req))
        self.assertEqual(self.store.claim_once(self.req), "CLAIMED")
        self.assertTrue(self.store.mark_write_attempt_once(self.req))
        self.assertFalse(self.store.mark_write_attempt_once(self.req))
        self.assertEqual(self.store.claim_once(self.req), "ALREADY_CLAIMED")
        self.assertTrue(self.store.confirm_once(self.req, "ci-event-12345"))
        self.assertTrue(self.store.confirm_once(self.req, "ci-event-12345"))
        self.assertFalse(self.store.confirm_once(self.req, "ci-event-different"))
        with self.connect() as conn:
            row = conn.execute("""SELECT state,event_id FROM nexus_v6_test.bookings
                    WHERE run_id=%s AND operation_ref=%s""",
                    (self.req.run_id, self.req.operation_ref)).fetchone()
        self.assertEqual(row, ("CONFIRMED", "ci-event-12345"))

    def test_slot_conflict(self):
        self.assertEqual(self.store.claim_once(self.req), "CLAIMED")
        other = Request(self.req.run_id, self.req.clinic_id,
                        "another-operation", self.req.slot_id)
        self.assertEqual(self.store.claim_once(other), "CONFLICT")
        with self.connect() as conn:
            count = conn.execute("SELECT count(*) FROM nexus_v6_test.bookings").fetchone()[0]
        self.assertEqual(count, 1)

    def test_expiry_and_revoked_relay_reject_writes(self):
        with self.connect() as conn:
            conn.execute("""UPDATE nexus_v6_test.runs SET relay_enabled=FALSE
                         WHERE run_id=%s""", (self.req.run_id,))
        self.assertEqual(self.store.claim_once(self.req), "DENIED")
        with self.connect() as conn:
            conn.execute("""UPDATE nexus_v6_test.runs
                SET relay_enabled=TRUE, closes_at=CLOCK_TIMESTAMP()-INTERVAL '1 second'
                WHERE run_id=%s""", (self.req.run_id,))
        self.assertEqual(self.store.claim_once(self.req), "DENIED")
        self.assertFalse(self.store.mark_write_attempt_once(self.req))

    def test_oversized_test_window_cannot_claim_or_write(self):
        with self.connect() as conn:
            conn.execute("""UPDATE nexus_v6_test.runs
                SET closes_at=CLOCK_TIMESTAMP()+INTERVAL '24 hours',
                    authority_until=CLOCK_TIMESTAMP()+INTERVAL '25 hours'
                WHERE run_id=%s""", (self.req.run_id,))
        self.assertFalse(self.store.authorize_under_lock(self.req))
        self.assertEqual(self.store.claim_once(self.req), "DENIED")
        self.assertFalse(self.store.mark_write_attempt_once(self.req))

    def test_competing_workers_only_one_reserves_slot(self):
        requests = [
            Request(self.req.run_id, self.req.clinic_id,
                    "competing-op-%02d" % i, self.req.slot_id)
            for i in range(8)
        ]
        def try_claim(req):
            return self.store.claim_once(req)
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(try_claim, requests))
        self.assertEqual(results.count("CLAIMED"), 1, results)
        self.assertEqual(results.count("CONFLICT"), 7, results)
        with self.connect() as conn:
            count = conn.execute("SELECT count(*) FROM nexus_v6_test.bookings").fetchone()[0]
        self.assertEqual(count, 1)

    def test_lease_committed_before_external_io_and_released(self):
        with self.store.provider_lease(self.req) as lease_ref:
            self.assertTrue(self.store.provider_lease_active_under_lock(self.req, lease_ref))
            # Independent connection proves the lease committed, not a
            # transaction still open in this process.
            with self.connect() as conn:
                state = conn.execute("""SELECT state FROM nexus_v6_test.leases
                          WHERE run_id=%s AND lease_ref=%s""",
                          (self.req.run_id, lease_ref)).fetchone()
            self.assertEqual(state, ("ACTIVE",))
        with self.connect() as conn:
            state = conn.execute("""SELECT state, released_at
                       FROM nexus_v6_test.leases
                       WHERE run_id=%s AND lease_ref=%s""",
                       (self.req.run_id, lease_ref)).fetchone()
        self.assertEqual(state[0], "RELEASED")
        self.assertIsNotNone(state[1])
        self.assertFalse(self.store.provider_lease_active_under_lock(self.req, lease_ref))

    def test_expiry_during_provider_io_prevents_closure(self):
        from scripts.v6_pg_lifecycle import V6PgLifecycle
        lifecycle = V6PgLifecycle(self.connect)
        with self.store.provider_lease(self.req) as lease_ref:
            with self.connect() as conn:
                conn.execute("""UPDATE nexus_v6_test.runs
                       SET closes_at=CLOCK_TIMESTAMP()-INTERVAL '1 second'
                       WHERE run_id=%s""", (self.req.run_id,))
            self.assertTrue(lifecycle.expire_once(self.req.run_id))
            self.assertFalse(lifecycle.close_empty_once(self.req.run_id))
            self.assertFalse(self.store.provider_lease_active_under_lock(self.req, lease_ref))
        self.assertTrue(lifecycle.close_empty_once(self.req.run_id))
        self.assertEqual(lifecycle.status(self.req.run_id)["fence_state"], "CLOSED")

    def test_relay_revocation_blocks_lease_acquisition(self):
        from scripts.v6_pg_ledger import V6StorageUnavailable
        with self.connect() as conn:
            conn.execute("""UPDATE nexus_v6_test.runs
                       SET relay_enabled=FALSE WHERE run_id=%s""",
                       (self.req.run_id,))
        with self.assertRaises(V6StorageUnavailable):
            with self.store.provider_lease(self.req):
                self.fail("Provider I/O must never start")



if __name__ == "__main__":
    unittest.main()
