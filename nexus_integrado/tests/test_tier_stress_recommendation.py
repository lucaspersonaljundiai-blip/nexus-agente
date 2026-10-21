"""Per-clinic plan economics: real provider tariffs must be verified externally."""
from __future__ import annotations
import sys
import unittest
from decimal import Decimal
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))

from nexus_adaptacao.billing import ClinicPlan
from nexus_adaptacao.tier_stress_recommendation import compare_clinic_tiers

PLANS = {
    "essencial": ClinicPlan("essencial",Decimal("697.00"),300,Decimal("2.50")),
    "avancado": ClinicPlan("avancado",Decimal("1197.00"),800,Decimal("1.80")),
}

def costs(**patch):
    d=dict(provider_per_message_brl=".01",ai_per_patient_brl=".05",
           infra_brl="10",support_brl="25",tax_rate=".1",
           monthly_variable_cost_cap_brl="10000")
    d.update(patch)
    return d

def compare(**patch):
    d=dict(plans=PLANS,projected_unique_patients=300,
           cost_assumptions=costs(),average_messages_per_patient="5",
           stressed_messages_per_patient="40")
    d.update(patch)
    return compare_clinic_tiers(**d)

class TierStressRecommendationTests(unittest.TestCase):
    def test_low_volume_prefers_cheaper_essential_plan(self):
        data=compare()
        self.assertEqual(data["suggested_plan_for_human_review"],"essencial")
        self.assertFalse(data["all_tiers_need_financial_review"])

    def test_high_volume_recommends_higher_capacity_plan(self):
        data=compare(projected_unique_patients=800)
        self.assertEqual(data["suggested_plan_for_human_review"],"avancado")

    def test_provider_cost_spike_blocks_all_plans(self):
        data=compare(cost_assumptions=costs(provider_per_message_brl="5"))
        self.assertTrue(data["all_tiers_need_financial_review"])
        self.assertIsNone(data["suggested_plan_for_human_review"])

    def test_customer_not_billed_per_message_or_professional(self):
        low=compare(stressed_messages_per_patient="40")
        high=compare(stressed_messages_per_patient="50")
        self.assertEqual(
            [x["monthly_revenue_brl"] for x in low["evaluated"]],
            [x["monthly_revenue_brl"] for x in high["evaluated"]])
        self.assertTrue(low["charges_per_clinic_and_patient_not_message"])
        self.assertTrue(low["does_not_auto_switch_contract"])
        self.assertTrue(low["human_approval_required"])

    def test_no_catalog_rejected(self):
        with self.assertRaises(ValueError):
            compare(plans={})

    def test_bad_plan_name_rejected(self):
        with self.assertRaises(ValueError):
            compare(plans={"wrong": PLANS["essencial"]})

    def test_boolean_patient_volume_rejected(self):
        with self.assertRaises(ValueError):
            compare(projected_unique_patients=True)

    def test_unexpected_cost_assumption_rejected(self):
        with self.assertRaises(ValueError):
            compare(cost_assumptions=costs(secret_or_personal_data="redacted"))

    def test_missing_cost_assumption_rejected(self):
        c=costs()
        del c["tax_rate"]
        with self.assertRaises(ValueError):
            compare(cost_assumptions=c)

    def test_same_count_is_never_live_quote(self):
        result=compare()
        self.assertTrue(result["simulation_only"])
        self.assertTrue(result["no_real_provider_tariffs_verified"])

if __name__=="__main__":
    unittest.main()
