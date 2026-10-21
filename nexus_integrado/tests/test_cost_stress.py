"""Cost stress tests: clinic/patient charging remains independent of messages."""
from __future__ import annotations
import sys
import unittest
from decimal import Decimal
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from nexus_adaptacao.billing import ClinicPlan
from nexus_adaptacao.cost_stress import assess_message_cost_stress


class CostStressTests(unittest.TestCase):
    def inputs(self, cap="100"):
        return dict(plan=ClinicPlan("exemplo", Decimal("500"), 200, Decimal("2")),
                    expected_patients=150, provider_per_message_brl="0.01",
                    ai_per_patient_brl="0.05", infra_brl="10",
                    support_brl="25", tax_rate=".1",
                    monthly_variable_cost_cap_brl=cap)

    def run_scenario(self, **kwargs):
        params=dict(plan_inputs=self.inputs(), average_messages_per_patient="5",
                    stressed_messages_per_patient="40")
        params.update(kwargs)
        return assess_message_cost_stress(**params)

    def test_same_revenue_with_more_messages(self):
        result=self.run_scenario()
        self.assertEqual(result["same_clinic_revenue_brl"], "500.00")
        self.assertTrue(result["no_message_based_customer_billing"])
        self.assertFalse(result["invoice_issued"])

    def test_cost_increases_with_higher_messages(self):
        result=self.run_scenario()
        self.assertLess(Decimal(result["normal_variable_cost_brl"]),
                        Decimal(result["stress_variable_cost_brl"]))

    def test_stress_exceeding_cost_cap_requires_review(self):
        result=self.run_scenario(plan_inputs=self.inputs(cap="25"))
        self.assertEqual(result["normal_risks"], [])
        self.assertIn("above_variable_cost_cap", result["stress_risks"])
        self.assertTrue(result["manual_financial_review_required"])

    def test_equal_volumes_are_valid(self):
        result=self.run_scenario(stressed_messages_per_patient="5")
        self.assertEqual(result["normal_variable_cost_brl"],
                         result["stress_variable_cost_brl"])

    def test_lower_stress_scenario_rejected(self):
        with self.assertRaises(ValueError):
            self.run_scenario(stressed_messages_per_patient="1")

    def test_boolean_volume_rejected(self):
        with self.assertRaises(ValueError):
            self.run_scenario(stressed_messages_per_patient=True)

    def test_nan_and_infinite_volume_rejected(self):
        for wrong in ("NaN", "Infinity", "-1", "100001"):
            with self.subTest(wrong=wrong), self.assertRaises(ValueError):
                self.run_scenario(stressed_messages_per_patient=wrong)

    def test_missing_required_premise_rejected(self):
        data=self.inputs()
        del data["tax_rate"]
        with self.assertRaises(ValueError):
            self.run_scenario(plan_inputs=data)

    def test_unexpected_premise_rejected(self):
        data=self.inputs()
        data["expected_messages_per_patient"]="9"
        with self.assertRaises(ValueError):
            self.run_scenario(plan_inputs=data)

    def test_human_review_required_even_when_below_cap(self):
        self.assertTrue(self.run_scenario()["needs_human_approval"])


if __name__=="__main__":
    unittest.main()
