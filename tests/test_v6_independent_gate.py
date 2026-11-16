import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from scripts.v6_independent_gate import V6Gate, Decision, decide

class V6GateTests(unittest.TestCase):
    def setUp(self):
        now = datetime(2026, 11, 15, 21, tzinfo=timezone.utc)
        self.g = V6Gate(now, now-timedelta(minutes=1), now+timedelta(minutes=10),
            now+timedelta(hours=1), "nia-v6-test-001", "test-calendar-id",
            "nexus_v6_test", True, True, True)

    def test_valid(self):
        self.assertEqual(decide(self.g), Decision.ALLOW)

    def test_expired(self):
        self.assertEqual(decide(replace(self.g, now=self.g.closes_at)), Decision.DENY)

    def test_reject_24_hour_test_window(self):
        self.assertEqual(decide(replace(
            self.g,
            closes_at=self.g.opens_at + timedelta(hours=24),
            authority_until=self.g.opens_at + timedelta(hours=25)
        )), Decision.DENY)

    def test_reject_long_authority_horizon(self):
        self.assertEqual(decide(replace(
            self.g, authority_until=self.g.closes_at+timedelta(hours=24)
        )), Decision.DENY)

    def test_no_exclusive_namespace(self):
        self.assertEqual(decide(replace(self.g, namespace_exclusive_verified=False)), Decision.DENY)

    def test_active_leases(self):
        self.assertEqual(decide(replace(self.g, leases_zero_verified=False)), Decision.DENY)

    def test_relay_not_off(self):
        self.assertEqual(decide(replace(self.g, relay_off_verified=False)), Decision.DENY)

if __name__ == "__main__":
    unittest.main()
