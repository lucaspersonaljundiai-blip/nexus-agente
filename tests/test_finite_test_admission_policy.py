import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from scripts.finite_test_admission_policy import Admission, RunAdmissionSnapshot, decide_new_run, write_allowed


class FiniteTestAdmissionPolicyTests(unittest.TestCase):
    def setUp(self):
        now = datetime(2026, 11, 15, 20, 0, tzinfo=timezone.utc)
        self.s = RunAdmissionSnapshot(
            now=now, opens_at=now - timedelta(minutes=1),
            closes_at=now + timedelta(minutes=9),
            authority_until=now + timedelta(minutes=12),
            fence_state="READY", relay_enabled=True,
            active_leases=0, unresolved_operations=0,
            prior_run_same_binding_active=False, unique_run_id=True,
            isolated_calendar_binding=True)

    def test_clean_run_allowed(self):
        self.assertEqual(decide_new_run(self.s), Admission.ALLOW)

    def test_expired_window_denied(self):
        self.assertEqual(decide_new_run(replace(self.s, now=self.s.closes_at)), Admission.DENY)

    def test_unknown_or_active_leases_require_recovery(self):
        for n in (None, 1):
            self.assertEqual(decide_new_run(replace(self.s, active_leases=n)), Admission.RECOVERY_REQUIRED)

    def test_unresolved_calendar_operation_requires_recovery(self):
        self.assertEqual(decide_new_run(replace(self.s, unresolved_operations=1)), Admission.RECOVERY_REQUIRED)

    def test_previous_run_same_binding_requires_recovery(self):
        self.assertEqual(decide_new_run(replace(self.s, prior_run_same_binding_active=True)), Admission.RECOVERY_REQUIRED)

    def test_new_calendar_alone_does_not_bypass_prior_run(self):
        self.assertEqual(decide_new_run(replace(self.s, prior_run_same_binding_active=True, isolated_calendar_binding=True)), Admission.RECOVERY_REQUIRED)

    def test_reused_run_id_denied(self):
        self.assertEqual(decide_new_run(replace(self.s, unique_run_id=False)), Admission.DENY)

    def test_missing_isolated_binding_denied(self):
        self.assertEqual(decide_new_run(replace(self.s, isolated_calendar_binding=False)), Admission.DENY)

    def test_per_write_fails_after_expiry(self):
        self.assertFalse(write_allowed(now=self.s.closes_at, closes_at=self.s.closes_at, authority_until=self.s.authority_until, fence_state="RUNNING", lease_valid=True, operation_claimed=True))

    def test_per_write_requires_claim(self):
        self.assertFalse(write_allowed(now=self.s.now, closes_at=self.s.closes_at, authority_until=self.s.authority_until, fence_state="RUNNING", lease_valid=True, operation_claimed=False))

    def test_per_write_active_allowed(self):
        self.assertTrue(write_allowed(now=self.s.now, closes_at=self.s.closes_at, authority_until=self.s.authority_until, fence_state="RUNNING", lease_valid=True, operation_claimed=True))


if __name__ == "__main__":
    unittest.main()
