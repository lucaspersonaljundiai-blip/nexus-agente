"""Disposable PostgreSQL integration test. Never use operational credentials.

Requires NIA_TEST_POSTGRES_DSN and a disposable database. The CI service
creates a fresh postgres container for this job. All test tables are temporary
to the isolated database, not a production migration.
"""
import os
import unittest
from concurrent.futures import ThreadPoolExecutor

from nia_postgres_budget_contract import SCHEMA, reserve_postgres, BudgetExceeded

DSN = os.environ.get("NIA_TEST_POSTGRES_DSN")
try:
    import psycopg
except ImportError:
    psycopg = None

@unittest.skipUnless(DSN and psycopg, "Requires isolated PostgreSQL and psycopg")
class PostgreSQLIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not DSN or psycopg is None:
            return
        with psycopg.connect(DSN) as db:
            with db.cursor() as cur:
                for table in ("nia_budget_confirmations","nia_budget_reservations","nia_budget_config"):
                    cur.execute("DROP TABLE IF EXISTS " + table)
                cur.execute(SCHEMA)
                cur.execute("INSERT INTO nia_budget_config (id,limit_micro) VALUES (1,100)")

    def setUp(self):
        with psycopg.connect(DSN) as db:
            db.execute("DELETE FROM nia_budget_confirmations")
            db.execute("DELETE FROM nia_budget_reservations")

    def _reserve(self, operation_id, amount):
        with psycopg.connect(DSN) as db:
            return reserve_postgres(db, operation_id=operation_id,
                                    amount_micro_usd=amount,limit_micro_usd=100)

    def test_concurrent_reservations_capped(self):
        def attempt(i):
            try:
                self._reserve("concurrent-"+str(i),30)
                return True
            except BudgetExceeded:
                return False
        with ThreadPoolExecutor(max_workers=8) as pool:
            accepted=list(pool.map(attempt,range(12)))
        self.assertEqual(sum(accepted),3)
        with psycopg.connect(DSN) as db:
            self.assertEqual(db.execute("SELECT SUM(amount_micro) FROM nia_budget_reservations").fetchone()[0],90)

    def test_duplicate_operation_replay(self):
        def attempt(_):
            return self._reserve("same-operation",60)
        with ThreadPoolExecutor(max_workers=6) as pool:
            self.assertEqual(list(pool.map(attempt,range(10))),["same-operation"]*10)
        with psycopg.connect(DSN) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM nia_budget_reservations").fetchone()[0],1)

    def test_failed_transaction_rolls_back(self):
        with self.assertRaises(BudgetExceeded):
            self._reserve("too-large",101)
        with psycopg.connect(DSN) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM nia_budget_reservations").fetchone()[0],0)

if __name__=="__main__":
    unittest.main()
