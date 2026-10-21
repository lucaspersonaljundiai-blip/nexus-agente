"""Offline NEXUS accounting: replays never redefine a clinic cost ceiling.

No messages sent, provider calls, patients, invoices or bank activity.
"""
from pathlib import Path
import tempfile
import unittest

from nexus_adaptacao.message_cost_ledger import MessageCostLedger

OP="op-"+"1"*32
OP2="op-"+"2"*32
MONTH="2026-10"


class CostCapReplayImmutabilityTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path=Path(temp.name)/"costs.sqlite"
        self.ledger=MessageCostLedger(self.path)

    def reserve(self, *, clinic="clinicA", period=MONTH, op=OP,
                cost="0.100000", cap="1.000000"):
        return self.ledger.reserve(
            clinic_id=clinic,month=period,intent_id=op,
            estimated_brl=cost,monthly_cap_brl=cap)

    def state(self,clinic="clinicA",period=MONTH):
        return self.ledger.month_summary(clinic_id=clinic,month=period)

    def test_01_first_reservation_authorized_offline_only(self):
        out=self.reserve()
        self.assertTrue(out["allowed"])
        self.assertTrue(out["simulation_only"])
        self.assertEqual(out["billable_patients_created"],0)

    def test_02_identical_replay_still_blocks_duplicate_send(self):
        self.reserve()
        out=self.reserve()
        self.assertFalse(out["allowed"])
        self.assertTrue(out["replay_blocked"])
        self.assertEqual(self.state()["reserved"],1)

    def test_03_replay_with_raised_budget_denied(self):
        self.reserve()
        before=self.state()
        with self.assertRaises(ValueError):
            self.reserve(cap="99.000000")
        self.assertEqual(self.state(),before)

    def test_04_replay_with_reduced_budget_denied(self):
        self.reserve()
        before=self.state()
        with self.assertRaises(ValueError):
            self.reserve(cap="0.300000")
        self.assertEqual(self.state(),before)

    def test_05_replay_with_different_estimate_denied(self):
        self.reserve()
        with self.assertRaises(ValueError):
            self.reserve(cost="0.110000")

    def test_06_replay_with_different_month_denied(self):
        self.reserve()
        with self.assertRaises(ValueError):
            self.reserve(period="2026-11")

    def test_07_budget_mismatch_after_settlement_denied(self):
        self.reserve()
        self.ledger.settle(clinic_id="clinicA",intent_id=OP,
                           actual_brl="0.050000",authenticated_receipt=True)
        with self.assertRaises(ValueError):
            self.reserve(cap="2.000000")
        self.assertEqual(self.state()["settled"],1)

    def test_08_budget_mismatch_after_unknown_delivery_denied(self):
        self.reserve()
        self.ledger.hold_uncertain(clinic_id="clinicA",intent_id=OP)
        with self.assertRaises(ValueError):
            self.reserve(cap="2.000000")
        self.assertEqual(self.state()["pending_review"],1)

    def test_09_budget_mismatch_after_proven_unsent_denied(self):
        self.reserve()
        self.ledger.release(clinic_id="clinicA",intent_id=OP,
                            provider_confirmed_not_sent=True)
        with self.assertRaises(ValueError):
            self.reserve(cap="2.000000")
        self.assertEqual(self.state()["released"],1)

    def test_10_new_intent_wrong_cap_still_denied(self):
        self.reserve()
        with self.assertRaises(ValueError):
            self.reserve(op=OP2,cap="2.000000")
        self.assertEqual(self.state()["reserved"],1)

    def test_11_new_intent_same_cap_can_reserve(self):
        self.reserve()
        out=self.reserve(op=OP2)
        self.assertTrue(out["allowed"])
        self.assertEqual(self.state()["reserved"],2)

    def test_12_other_clinic_has_independent_budget(self):
        self.reserve()
        out=self.reserve(clinic="clinicB",cap="8.000000")
        self.assertTrue(out["allowed"])
        self.assertEqual(self.state("clinicB")["monthly_cap_brl"],"8.000000")
        self.assertEqual(self.state()["monthly_cap_brl"],"1.000000")

    def test_13_other_month_has_independent_budget(self):
        self.reserve()
        out=self.reserve(period="2026-11",op=OP2,cap="8.000000")
        self.assertTrue(out["allowed"])
        self.assertEqual(self.state("clinicA","2026-11")["monthly_cap_brl"],
                         "8.000000")
        self.assertEqual(self.state()["monthly_cap_brl"],"1.000000")

    def test_14_reopened_database_preserves_original_budget(self):
        self.reserve()
        other=MessageCostLedger(self.path)
        with self.assertRaises(ValueError):
            other.reserve(clinic_id="clinicA",month=MONTH,intent_id=OP,
                          estimated_brl="0.100000",monthly_cap_brl="2.000000")
        self.assertEqual(other.month_summary(clinic_id="clinicA",month=MONTH)
                         ["monthly_cap_brl"],"1.000000")

    def test_15_no_patient_or_professional_charges(self):
        self.reserve()
        out=self.state()
        self.assertFalse(out["customer_charged_per_message"])
        self.assertFalse(out["customer_charged_per_professional"])
        self.assertEqual(out["patients_billed"],0)
        self.assertEqual(out["messages_sent_here"],0)

    def test_16_failed_cost_cap_replay_does_not_mutate_other_tenant(self):
        self.reserve()
        self.reserve(clinic="clinicB",cap="0.500000")
        before_b=self.state("clinicB")
        with self.assertRaises(ValueError):
            self.reserve(cap="10.000000")
        self.assertEqual(before_b,self.state("clinicB"))


if __name__=="__main__":
    unittest.main()
