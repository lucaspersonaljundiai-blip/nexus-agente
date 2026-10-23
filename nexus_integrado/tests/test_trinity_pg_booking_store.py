"""No-database contract tests for the opt-in PostgreSQL store.

These verify parameter binding and transaction calls only; they are NOT
PostgreSQL client/server, concurrency, isolation or crash-recovery tests.
"""
import unittest
from trinity_pg_booking_store import PostgresBookingStore

class Cursor:
    def __init__(self, result):
        self.result = result
        self.sql = None
        self.params = None
    def __enter__(self): return self
    def __exit__(self, *args): return False
    def execute(self, sql, params):
        self.sql, self.params = sql, params
    def fetchone(self): return self.result

class Connection:
    def __init__(self, result):
        self.cursor_obj = Cursor(result)
        self.commits = 0
    def __enter__(self): return self
    def __exit__(self, *args): return False
    def cursor(self): return self.cursor_obj
    def commit(self): self.commits += 1

class PgStoreContractTests(unittest.TestCase):
    def test_claim_uses_bound_clinic_and_commits(self):
        connection = Connection(("b1",))
        store = PostgresBookingStore(lambda: connection, "clinicA")
        self.assertTrue(store.claim("b1", "slot1"))
        self.assertEqual(connection.cursor_obj.params, ("clinicA", "b1", "slot1"))
        self.assertEqual(connection.commits, 1)
    def test_conflicting_claim_does_not_win(self):
        self.assertFalse(PostgresBookingStore(lambda: Connection(None), "clinicA").claim("b2", "slot1"))
    def test_finalize_applied_requires_event_id(self):
        connection = Connection(("b1",))
        store = PostgresBookingStore(lambda: connection, "clinicA")
        self.assertFalse(store.finalize("b1", "applied", None))
        self.assertEqual(connection.commits, 0)
    def test_finalize_checks_claimed_and_clinic(self):
        connection = Connection(("b1",))
        store = PostgresBookingStore(lambda: connection, "clinicA")
        self.assertTrue(store.finalize("b1", "applied", "event1"))
        self.assertEqual(connection.cursor_obj.params,
                         ("applied", "event1", "clinicA", "b1"))
        self.assertIn("state = 'claimed'", connection.cursor_obj.sql)
    def test_finalize_lost_claim_is_not_success(self):
        store = PostgresBookingStore(lambda: Connection(None), "clinicA")
        self.assertFalse(store.finalize("b1", "applied", "event1"))
    def test_read_is_scoped_to_clinic(self):
        connection = Connection(("unknown", None))
        result = PostgresBookingStore(lambda: connection, "clinicA").read("b1")
        self.assertEqual(result.state, "unknown")
        self.assertEqual(connection.cursor_obj.params, ("clinicA", "b1"))

if __name__ == "__main__":
    unittest.main()
