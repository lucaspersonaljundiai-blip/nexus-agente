import unittest
from dataclasses import replace
from scripts.used_custody_close_gate import UsedCustodyEvidence, Decision, classify_used_custody


class UsedCustodyCloseGateTests(unittest.TestCase):
    def setUp(self):
        self.e = UsedCustodyEvidence(
            run_id="nia-pilot-20261115-v5", operation_ref="opaque-test-op",
            booking_run_id="nia-pilot-20261115-v5",
            booking_operation_ref="opaque-test-op",
            calendar_run_id="nia-pilot-20261115-v5",
            calendar_operation_ref="opaque-test-op",
            remote_result="MATCH", relay_off_verified=True,
            active_leases=0, fence_state="RUNNING")

    def test_ready_only_with_linked_evidence(self):
        self.assertEqual(classify_used_custody(self.e), Decision.READY)

    def test_unknown_remote_holds(self):
        self.assertEqual(classify_used_custody(replace(self.e, remote_result="UNKNOWN")), Decision.HOLD)

    def test_unlinked_booking_holds(self):
        self.assertEqual(classify_used_custody(replace(self.e, booking_operation_ref="other")), Decision.HOLD)

    def test_unlinked_calendar_holds(self):
        self.assertEqual(classify_used_custody(replace(self.e, calendar_run_id="other")), Decision.HOLD)

    def test_relay_on_holds(self):
        self.assertEqual(classify_used_custody(replace(self.e, relay_off_verified=False)), Decision.HOLD)

    def test_leases_unknown_holds(self):
        self.assertEqual(classify_used_custody(replace(self.e, active_leases=None)), Decision.HOLD)

    def test_active_lease_holds(self):
        self.assertEqual(classify_used_custody(replace(self.e, active_leases=1)), Decision.HOLD)

    def test_expired_not_closed(self):
        self.assertEqual(classify_used_custody(replace(self.e, fence_state="RUNNING")), Decision.READY)

    def test_closed_requires_receipt(self):
        self.assertEqual(classify_used_custody(replace(self.e, fence_state="CLOSED")), Decision.HOLD)
        self.assertEqual(classify_used_custody(replace(self.e, fence_state="CLOSED", close_receipt_verified=True)), Decision.CLOSED)


if __name__ == "__main__":
    unittest.main()
