"""Independent local SQLite concurrency checks; no providers or delivery claims."""
import sqlite3
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

from nexus_adaptacao.pilot_contact_policy import bootstrap_contact_budget, reserve_contact

NOW = datetime(2026, 10, 24, 12, tzinfo=timezone.utc)


class ContactBudgetConcurrencyReview(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / 'quota.sqlite'
        with sqlite3.connect(self.path) as db:
            bootstrap_contact_budget(db, 'clinic', max_daily=1)

    def race(self, offers):
        barrier = threading.Barrier(2)

        def worker(offer):
            db = sqlite3.connect(self.path, timeout=5, isolation_level=None)
            try:
                barrier.wait(timeout=5)
                db.execute('BEGIN IMMEDIATE')
                result = reserve_contact(db, 'clinic', 'patient', offer, now=NOW)
                db.commit()
                return result
            finally:
                db.close()

        with ThreadPoolExecutor(max_workers=2) as executor:
            return list(executor.map(worker, offers))

    def count(self):
        with sqlite3.connect(self.path) as db:
            return db.execute('SELECT count(*) FROM cascade_contact_attempts').fetchone()[0]

    def test_distinct_offers_compete_for_one_daily_reservation(self):
        self.assertEqual(sorted(self.race(('offer-a', 'offer-b'))), [False, True])
        self.assertEqual(self.count(), 1)

    def test_same_offer_replay_uses_one_reservation_under_contention(self):
        self.assertEqual(self.race(('same-offer', 'same-offer')), [True, True])
        self.assertEqual(self.count(), 1)

    def test_rolled_back_worker_does_not_exhaust_next_connection(self):
        db = sqlite3.connect(self.path, isolation_level=None)
        try:
            db.execute('BEGIN IMMEDIATE')
            self.assertTrue(reserve_contact(db, 'clinic', 'patient', 'rolled-back', now=NOW))
            db.rollback()
        finally:
            db.close()
        self.assertEqual(self.count(), 0)
        self.assertEqual(sorted(self.race(('next-a', 'next-b'))), [False, True])
        self.assertEqual(self.count(), 1)


if __name__ == '__main__':
    unittest.main()
