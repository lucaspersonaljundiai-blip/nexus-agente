import unittest
from decimal import Decimal
from nexus_adaptacao.billing import SIMULATION_PLANS, ClinicPlan
from nexus_adaptacao.billing_forecast import CostAssumptions,forecast,compare_plans

ZERO=CostAssumptions(Decimal('0'),Decimal('0'),Decimal('0'),Decimal('0'),Decimal('0'))
ASSUMPTIONS=CostAssumptions(Decimal('3'),Decimal('.06'),Decimal('.10'),Decimal('50'),Decimal('3'))

class CostTests(unittest.TestCase):
    def test_no_cost(self):
        x=forecast(SIMULATION_PLANS['essencial'],200,ZERO)
        self.assertEqual(x['contribution_brl'],'697.00')
    def test_cost_explicit(self):
        x=forecast(SIMULATION_PLANS['essencial'],200,ASSUMPTIONS)
        self.assertEqual(x['provider_cost_brl'],'36.00')
        self.assertEqual(x['ai_cost_brl'],'20.00')
        self.assertEqual(x['payment_fees_brl'],'20.91')
        self.assertEqual(x['contribution_brl'],'570.09')
    def test_excess_calculated(self):
        x=forecast(SIMULATION_PLANS['essencial'],350,ZERO)
        self.assertEqual(x['revenue_hypothesis_brl'],'822.00')
    def test_founder_discount_on_base(self):
        x=forecast(SIMULATION_PLANS['essencial'],350,ZERO,founder_discount=Decimal('.5'))
        self.assertEqual(x['revenue_hypothesis_brl'],'473.50')
    def test_observer_zero_income_but_costs(self):
        x=forecast(SIMULATION_PLANS['essencial'],200,ASSUMPTIONS,observation=True)
        self.assertEqual(x['revenue_hypothesis_brl'],'0.00')
        self.assertTrue(x['negative_contribution'])
    def test_bad_provider_cost(self):
        with self.assertRaises(ValueError):CostAssumptions(1,-1,1,1,1)
    def test_high_payment_fee(self):
        with self.assertRaises(ValueError):CostAssumptions(1,1,1,1,101)
    def test_nan_rejected(self):
        with self.assertRaises(ValueError):CostAssumptions(Decimal('NaN'),1,1,1,1)
    def test_non_assumption_rejected(self):
        with self.assertRaises(TypeError):forecast(SIMULATION_PLANS['essencial'],100,{})
    def test_cheapest_plan(self):
        self.assertEqual(compare_plans(250,ZERO)['cheapest_for_clinic'],'essencial')
        self.assertEqual(compare_plans(800,ZERO)['cheapest_for_clinic'],'avancado')
    def test_no_auto_switch(self):
        self.assertFalse(compare_plans(800,ZERO)['auto_changes_contract'])
    def test_negative_margin(self):
        a=CostAssumptions(10,100,100,100,0)
        self.assertTrue(forecast(SIMULATION_PLANS['essencial'],1,a)['negative_contribution'])
    def test_missing_catalog(self):
        with self.assertRaises(ValueError):compare_plans(100,ZERO,plans={})
    def test_bad_count(self):
        with self.assertRaises(ValueError):forecast(SIMULATION_PLANS['essencial'],-1,ZERO)

if __name__=='__main__':unittest.main()