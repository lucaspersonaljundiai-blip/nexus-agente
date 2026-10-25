"""Independent integration-boundary regressions; scripted DBAPI, no PostgreSQL."""
import unittest
from datetime import timedelta
import test_google_shared_occupancy_projection as projection_fixture


class SourceLinkTests(unittest.TestCase):
    def setUp(self):
        self.fixture = projection_fixture.ProjectionTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.initial_booking()

    def test_distinct_create_and_booking_hash_domains_are_allowed(self):
        f = self.fixture
        self.assertNotEqual(f.c.creates[0]['occupancy_digest'], f.c.books[0]['occupancy_digest'])
        self.assertEqual({'create', 'booking'}, {h.lane for h in f.read()})

    def test_initial_raw_interval_mismatch_rejects_entire_projection(self):
        f = self.fixture
        f.c.books[0]['starts'] += timedelta(seconds=1)
        f.denied()

    def test_initial_policy_digest_mismatch_rejects_entire_projection(self):
        f = self.fixture
        f.c.books[0]['buffer_policy_digest'] = '0' * 64
        f.denied()

    def test_pending_source_digest_must_match_booking_domain(self):
        f = self.fixture
        f.c.books[0]['pending'] = 'pending'
        f.c.ops = [dict(f.f.cursor.op, operation_id='pending', state='unknown')]
        self.assertEqual(4, len(f.read()))
        # A valid CREATE-domain digest cannot replace the booking-domain link.
        f.c.ops[0]['source_occupancy_digest'] = f.c.creates[0]['occupancy_digest']
        f.denied()

    def test_pending_raw_source_mismatch_rejected_even_with_matching_hash(self):
        f = self.fixture
        f.c.books[0]['pending'] = 'pending'
        f.c.ops = [dict(f.f.cursor.op, operation_id='pending', state='unknown')]
        f.c.ops[0]['source_buffer_after_seconds'] += 1
        f.denied()


if __name__ == '__main__':
    unittest.main()
