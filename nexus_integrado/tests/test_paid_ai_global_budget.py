"""Offline global/clinic paid AI budget tests: zero provider calls."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
import sqlite3
import unittest

from nexus_adaptacao.paid_ai_global_budget import OfflineAIBudget

MONTH = "2026-10"
A = "clinic-A"
B = "clinic-B"
OP = "ai-" + "a"*32
OP2 = "ai-" + "b"*32


class OfflineAIBudgetTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "ai_budget.sqlite"
        self.budget = OfflineAIBudget(self.path)

    def setup_caps(self, *, global_usd="0.070000",
                   clinic_a="0.050000", clinic_b="0.050000"):
        self.budget.configure_month(month=MONTH, project_cap_usd=global_usd)
        self.budget.configure_clinic(month=MONTH, clinic_id=A,
                                     clinic_cap_usd=clinic_a)
        self.budget.configure_clinic(month=MONTH, clinic_id=B,
                                     clinic_cap_usd=clinic_b)

    def reserve(self, *, clinic_id=A, operation_id=OP, estimate="0.010000"):
        return self.budget.reserve_mock(month=MONTH, clinic_id=clinic_id,
                                        operation_id=operation_id,
                                        estimated_max_usd=estimate)

    def test_default_denies_without_configured_budget(self):
        with self.assertRaises(PermissionError):
            self.reserve()
        self.assertFalse(self.path.read_bytes().find(b"Anthropic API") >= 0)

    def test_caps_are_immutable_per_month(self):
        self.setup_caps()
        self.budget.configure_month(month=MONTH, project_cap_usd="0.070000")
        self.budget.configure_clinic(month=MONTH, clinic_id=A,
                                     clinic_cap_usd="0.050000")
        with self.assertRaises(ValueError):
            self.budget.configure_month(month=MONTH, project_cap_usd="0.090000")
        with self.assertRaises(ValueError):
            self.budget.configure_clinic(month=MONTH, clinic_id=A,
                                         clinic_cap_usd="0.040000")

    def test_clinic_cap_cannot_exceed_global(self):
        self.budget.configure_month(month=MONTH, project_cap_usd="0.010000")
        with self.assertRaises(ValueError):
            self.budget.configure_clinic(month=MONTH, clinic_id=A,
                                         clinic_cap_usd="0.020000")

    def test_clinic_configuration_requires_global(self):
        with self.assertRaises(PermissionError):
            self.budget.configure_clinic(month=MONTH, clinic_id=A,
                                         clinic_cap_usd="0.020000")

    def test_reservation_holds_both_caps_and_no_credit_spend(self):
        self.setup_caps()
        result = self.reserve()
        self.assertTrue(result["allowed"])
        self.assertTrue(result["simulation_only"])
        self.assertEqual(result["provider_calls_made"], 0)
        self.assertEqual(result["global_remaining_usd"], "0.060000")
        self.assertEqual(result["clinic_remaining_usd"], "0.040000")
        snapshot = self.budget.snapshot(month=MONTH, clinic_id=A)
        self.assertEqual(snapshot["global_used_usd"], "0.010000")
        self.assertEqual(snapshot["clinic_used_usd"], "0.010000")

    def test_clinic_cap_blocks_even_with_global_room(self):
        self.setup_caps(global_usd="0.100000", clinic_a="0.020000")
        self.assertTrue(self.reserve(estimate="0.020000")["allowed"])
        output = self.reserve(operation_id=OP2, estimate="0.001000")
        self.assertFalse(output["allowed"])
        self.assertEqual(output["state"], "clinic_limit")

    def test_global_cap_blocks_second_clinic(self):
        self.setup_caps(global_usd="0.050000")
        self.assertTrue(self.reserve(estimate="0.040000")["allowed"])
        blocked = self.reserve(clinic_id=B, estimate="0.020000")
        self.assertEqual(blocked["state"], "global_limit")
        self.assertEqual(self.budget.snapshot(month=MONTH)["global_used_usd"],
                         "0.040000")

    def test_two_clinics_cannot_use_each_others_budgets(self):
        self.setup_caps(global_usd="0.050000", clinic_a="0.010000",
                        clinic_b="0.040000")
        self.assertTrue(self.reserve(estimate="0.010000")["allowed"])
        self.assertEqual(self.reserve(operation_id=OP2,estimate="0.001000")
                         ["state"], "clinic_limit")
        self.assertTrue(self.reserve(clinic_id=B, estimate="0.040000")["allowed"])

    def test_replay_is_denied_and_does_not_spend_again(self):
        self.setup_caps()
        self.reserve()
        result = self.reserve()
        self.assertFalse(result["allowed"])
        self.assertTrue(result["replay_blocked"])
        self.assertEqual(self.budget.snapshot(month=MONTH)["global_used_usd"],
                         "0.010000")

    def test_op_id_reuse_with_different_amount_is_rejected(self):
        self.setup_caps()
        self.reserve()
        with self.assertRaises(ValueError):
            self.reserve(estimate="0.020000")
        with self.assertRaises(ValueError):
            self.budget.reserve_mock(month="2026-11", clinic_id=A,
                                     operation_id=OP, estimated_max_usd="0.010000")

    def test_release_restores_capacity_only_if_unsent(self):
        self.setup_caps(global_usd="0.050000")
        self.reserve(estimate="0.040000")
        with self.assertRaises(PermissionError):
            self.budget.release_mock(clinic_id=A, operation_id=OP,
                                     confirmed_no_provider_call=False)
        result = self.budget.release_mock(
            clinic_id=A, operation_id=OP, confirmed_no_provider_call=True)
        self.assertEqual(result["state"], "released")
        self.assertEqual(self.budget.snapshot(month=MONTH)["global_used_usd"],
                         "0.000000")
        self.assertTrue(self.reserve(operation_id=OP2,estimate="0.040000")["allowed"])
        self.assertFalse(self.reserve(estimate="0.040000")["allowed"])

    def test_uncertain_operation_holds_budget_and_blocks_release(self):
        self.setup_caps()
        self.reserve(estimate="0.050000")
        result = self.budget.hold_uncertain_mock(clinic_id=A, operation_id=OP)
        self.assertEqual(result["state"], "review_required")
        self.assertFalse(self.reserve(estimate="0.050000")["allowed"])
        with self.assertRaises(PermissionError):
            self.budget.release_mock(clinic_id=A, operation_id=OP,
                                     confirmed_no_provider_call=True)
        self.assertEqual(self.budget.snapshot(month=MONTH)["global_used_usd"],
                         "0.050000")

    def test_mock_receipt_overrun_is_recorded_not_hidden(self):
        self.setup_caps(global_usd="0.020000",clinic_a="0.010000",
                        clinic_b="0.010000")
        self.reserve(estimate="0.010000")
        outcome = self.budget.settle_mock(
            clinic_id=A, operation_id=OP, observed_usd="0.030000",
            receipt_authenticated_upstream=True)
        self.assertTrue(outcome["global_over_cap"])
        self.assertTrue(outcome["clinic_over_cap"])
        self.assertTrue(outcome["over_estimate"])
        self.assertTrue(outcome["manual_review_required"])
        self.assertEqual(self.budget.snapshot(month=MONTH)["global_used_usd"],
                         "0.030000")
        self.assertEqual(self.reserve(clinic_id=B)["state"], "global_limit")

    def test_unverified_or_conflicting_mock_receipt_is_rejected(self):
        self.setup_caps()
        self.reserve()
        with self.assertRaises(PermissionError):
            self.budget.settle_mock(clinic_id=A, operation_id=OP,
                                    observed_usd="0.010000",
                                    receipt_authenticated_upstream=1)
        self.budget.settle_mock(clinic_id=A, operation_id=OP,
                                observed_usd="0.009000",
                                receipt_authenticated_upstream=True)
        identical = self.budget.settle_mock(clinic_id=A, operation_id=OP,
                                            observed_usd="0.009000",
                                            receipt_authenticated_upstream=True)
        self.assertTrue(identical["idempotent"])
        with self.assertRaises(ValueError):
            self.budget.settle_mock(clinic_id=A, operation_id=OP,
                                    observed_usd="0.008000",
                                    receipt_authenticated_upstream=True)

    def test_global_budget_is_atomic_under_parallel_clinics(self):
        self.setup_caps(global_usd="0.050000")
        operations = [(A,"ai-"+format(i, "032x"))
                      for i in range(5)] + [
                      (B,"ai-"+format(i+5, "032x")) for i in range(5)]
        def reserve(pair):
            clinic, op = pair
            return self.reserve(clinic_id=clinic,operation_id=op,
                                estimate="0.010000")
        with ThreadPoolExecutor(max_workers=10) as pool:
            results = list(pool.map(reserve,operations))
        self.assertEqual(sum(x["allowed"] for x in results), 5)
        self.assertEqual(self.budget.snapshot(month=MONTH)["global_used_usd"],
                         "0.050000")

    def test_reopen_keeps_reservations_and_limits(self):
        self.setup_caps()
        self.reserve()
        self.budget = OfflineAIBudget(self.path)
        self.assertFalse(self.reserve()["allowed"])
        self.assertEqual(self.budget.snapshot(month=MONTH,clinic_id=A)
                         ["clinic_used_usd"], "0.010000")

    def test_invalid_financial_inputs_fail_closed(self):
        for bad in (True,False,0,-1,"NaN","Infinity", "0.0000001", "100001", "x"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.budget.configure_month(month=MONTH, project_cap_usd=bad)
        self.setup_caps()
        with self.assertRaises(ValueError):
            self.reserve(operation_id="patient-phone-number")
        with self.assertRaises(ValueError):
            self.reserve(clinic_id="")
        with self.assertRaises(ValueError):
            self.budget.configure_month(month="2026-99", project_cap_usd=1)

    def test_persisted_schema_is_minimal_and_has_no_patient_fields(self):
        self.setup_caps()
        self.reserve()
        with sqlite3.connect(self.path) as db:
            names = [r[1] for r in db.execute("PRAGMA table_info(ai_project_intents)")]
        self.assertEqual(names, ["clinic_id","operation_id","month",
                                 "reserved_micros","actual_micros","state"])
        self.assertFalse(any(any(p in n.lower() for p in
                ("phone","message","patient","email","token","clinical"))
                for n in names))


if __name__ == "__main__":
    unittest.main()
