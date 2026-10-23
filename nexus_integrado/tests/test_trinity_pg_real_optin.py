"""Opt-in integration test against a disposable PostgreSQL database only.

Requires NEXUS_TRINITY_TEST_PG_DSN and psycopg. NEVER points at Render by default.
Use an isolated DB with the trinity_test_booking_claim migration applied.
"""
import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

from trinity_pg_booking_store import PostgresBookingStore

DSN = os.environ.get("NEXUS_TRINITY_TEST_PG_DSN")
try:
    import psycopg
except ImportError:
    psycopg = None


def _disposable_local_dsn(dsn):
    """Refuse remote databases and unmarked databases even if DSN is set."""
    if not dsn or psycopg is None:
        return False
    try:
        from psycopg.conninfo import conninfo_to_dict
        config = conninfo_to_dict(dsn)
        return (config.get("host") in ("127.0.0.1", "localhost", "::1")
                and config.get("dbname", "").startswith("nexus_trinity_disposable_")
                and not config.get("hostaddr")
                and not config.get("service"))
    except (ValueError, TypeError):
        return False

@unittest.skipUnless(_disposable_local_dsn(DSN),
                     "explicit loopback PostgreSQL and nexus_trinity_disposable_ DB required")
class RealPgConcurrencyTests(unittest.TestCase):
    def setUp(self):
        self.clinic = "trinity_test_" + uuid4().hex
        self.slot = "doctor:2026-10-25T10:00Z"
        self.store = PostgresBookingStore(lambda: psycopg.connect(DSN), self.clinic)

    def tearDown(self):
        # Clean up only rows for this generated synthetic clinic, never truncate.
        with psycopg.connect(DSN) as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM trinity_test_booking_claim WHERE clinic_id=%s",
                            (self.clinic,))
            conn.commit()

    def test_four_concurrent_workers_only_one_wins(self):
        def compete(index):
            return self.store.claim(f"booking{index}", self.slot)
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(compete, range(4)))
        self.assertEqual(sum(results), 1)
        with psycopg.connect(DSN) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT count(*) FROM trinity_test_booking_claim WHERE clinic_id=%s",
                            (self.clinic,))
                self.assertEqual(cur.fetchone()[0], 1)

    def test_commit_visible_from_new_connection(self):
        self.assertTrue(self.store.claim("booking1", self.slot))
        self.assertTrue(self.store.finalize("booking1", "applied", "event1"))
        fresh = PostgresBookingStore(lambda: psycopg.connect(DSN), self.clinic)
        result = fresh.read("booking1")
        self.assertEqual((result.state, result.event_id), ("applied", "event1"))
        self.assertFalse(fresh.claim("booking2", self.slot))

if __name__ == "__main__":
    unittest.main()
