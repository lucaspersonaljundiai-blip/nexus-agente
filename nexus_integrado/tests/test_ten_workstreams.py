"""New isolated workstream controls; entirely fictional/offline."""
import sys
import unittest
from pathlib import Path
from datetime import datetime, timedelta, timezone
from decimal import Decimal
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from nexus_adaptacao.billing import ClinicPlan, SIMULATION_PLANS
from nexus_adaptacao.financial_scenarios import simulate_unit_economics, simulate_volume_scenarios
from nexus_adaptacao.pilot_readiness import Evidence, GATES, assess_production_readiness
from nexus_adaptacao.aggregate_metrics import PeriodTotals, build_clinic_summary
from nexus_adaptacao.lead_qualification import ClinicProfile, qualify

COSTS = dict(average_messages_per_patient=10,
             provider_cost_per_message_brl='0.05', ai_cost_per_patient_brl='0.20',
             infrastructure_brl='40', support_brl='60', taxes_fraction='0.10')
PLAN = ClinicPlan('teste', Decimal('200'), 100, Decimal('2'))
NOW = datetime(2026, 10, 20, 17, tzinfo=timezone.utc)

class TestCosts(unittest.TestCase):
    def simulate(self, patients=100, **kw):
        costs = dict(COSTS)
        costs.update(kw)
        return simulate_unit_economics(plan=PLAN, patients=patients, **costs)

    def test_normal_profit_math(self):
        r = self.simulate()
        self.assertEqual(r['revenue_brl'], '200.00')
        self.assertEqual(r['provider_brl'], '50.00')
        self.assertEqual(r['ai_brl'], '20.00')
        self.assertEqual(r['tax_estimate_brl'], '20.00')
        self.assertEqual(r['operating_contribution_brl'], '10.00')
        self.assertEqual(r['operating_margin_pct'], '5.00')

    def test_overage_is_per_patient_not_per_message(self):
        self.assertEqual(self.simulate(110)['revenue_brl'], '220.00')
        self.assertEqual(self.simulate(110, average_messages_per_patient=100)['revenue_brl'], '220.00')

    def test_many_professionals_not_accepted_as_pricing_input(self):
        with self.assertRaises(TypeError):
            self.simulate(doctors=15)

    def test_negative_contribution_flag(self):
        r = self.simulate(500, provider_cost_per_message_brl=2)
        self.assertTrue(r['negative_contribution'])

    def test_zero_revenue_margin_unknown(self):
        r = self.simulate(0, observation=True)
        self.assertIsNone(r['operating_margin_pct'])
        self.assertEqual(r['operating_contribution_brl'], '-100.00')

    def test_observation_month_zero_revenue_even_if_usage(self):
        r = self.simulate(15, observation=True)
        self.assertEqual(r['revenue_brl'], '0.00')
        self.assertEqual(r['provider_brl'], '7.50')

    def test_base_discount_does_not_reduce_overage(self):
        r = self.simulate(110, base_discount='0.50')
        self.assertEqual(r['revenue_brl'], '120.00')

    def test_bad_numeric(self):
        for v in ('NaN','Infinity','-1','oops', True):
            with self.subTest(v=v), self.assertRaises(ValueError):
                self.simulate(ai_cost_per_patient_brl=v)

    def test_bad_fraction(self):
        for v in ('1.01', '-0.1', 'NaN'):
            with self.subTest(v=v), self.assertRaises(ValueError):
                self.simulate(taxes_fraction=v)

    def test_patient_count_validation(self):
        for v in (True, 1.5, -1):
            with self.subTest(v=v), self.assertRaises(ValueError):
                self.simulate(v)

    def test_price_precision_uses_decimal(self):
        r = self.simulate(3, provider_cost_per_message_brl='0.003', ai_cost_per_patient_brl='0.123')
        self.assertEqual(r['provider_brl'], '0.09')

    def test_scenario_grid(self):
        rs = simulate_volume_scenarios(plans=SIMULATION_PLANS, volumes=(100,500,900), cost_assumptions=COSTS)
        self.assertEqual(len(rs), 6)
        self.assertTrue(all(r['simulation_only'] for r in rs))

    def test_scenario_rejects_empty(self):
        with self.assertRaises(ValueError):
            simulate_volume_scenarios(plans={}, volumes=(50,), cost_assumptions=COSTS)

    def test_no_invoice_performed(self):
        self.assertTrue(self.simulate()['does_not_invoice'])

class TestReadiness(unittest.TestCase):
    def report(self, ev): return assess_production_readiness(ev, now=NOW)
    def test_empty_never_ready(self):
        r=self.report({})
        self.assertEqual(len(r['blocked']),len(GATES))
        self.assertFalse(r['technical_gates_satisfied'])
    def test_one_missing_blocks(self):
        ev={k: Evidence(True, 'EVID-123', NOW, 'production') for k in GATES}
        ev.pop('backup_restore')
        self.assertEqual(self.report(ev)['blocked'], ['backup_restore'])
    def test_all_evidence_still_requires_human(self):
        ev={k: Evidence(True, 'EVID-123', NOW, 'production') for k in GATES}
        r=self.report(ev)
        self.assertTrue(r['technical_gates_satisfied'])
        self.assertFalse(r['production_authorized'])
    def test_staging_cannot_validate_prod(self):
        self.assertIn('meta_whatsapp',self.report({'meta_whatsapp':Evidence(True,'EVID-123',NOW,'staging')})['blocked'])
    def test_outdated_evidence_fails(self):
        t=NOW-timedelta(days=31)
        self.assertIn('meta_whatsapp',self.report({'meta_whatsapp':Evidence(True,'EVID-123',t,'production')})['blocked'])
    def test_future_evidence_fails(self):
        t=NOW+timedelta(hours=1)
        self.assertIn('meta_whatsapp',self.report({'meta_whatsapp':Evidence(True,'EVID-123',t,'production')})['blocked'])
    def test_no_evidence_notes_fails(self):
        self.assertIn('meta_whatsapp',self.report({'meta_whatsapp':Evidence(True,'',NOW,'production')})['blocked'])
    def test_false_mark_fails(self):
        self.assertIn('meta_whatsapp',self.report({'meta_whatsapp':Evidence(False,'EVID-123',NOW,'production')})['blocked'])
    def test_unknown_gate_rejected(self):
        with self.assertRaises(ValueError):self.report({'unknown':Evidence(True,'EVID-123',NOW,'production')})
    def test_naive_clock_rejected(self):
        with self.assertRaises(ValueError):assess_production_readiness({},now=datetime(2026,10,20))
    def test_impossible_max_age_rejected(self):
        with self.assertRaises(ValueError):assess_production_readiness({},now=NOW,max_evidence_age_days=-1)
    def test_wrong_evidence_type_fails_closed(self):
        self.assertIn('meta_whatsapp',self.report({'meta_whatsapp':True})['blocked'])

class TestMetrics(unittest.TestCase):
    def totals(self,**kw):
        base = dict(available_slots=100,filled_slots=80,cancelled_slots=10,
                    recovered_cancelled_slots=5,offers_delivered=30,offers_accepted=15,
                    net_new_bookings=8,advanced_appointments=20,interruptions_to_professional=1)
        base.update(kw)
        return PeriodTotals(**base)
    def test_aggregates(self):
        r=build_clinic_summary(self.totals())
        self.assertEqual(r['utilization_pct'],'80.00')
        self.assertEqual(r['cancellation_recovery_pct'],'50.00')
        self.assertEqual(r['poll_acceptance_pct'],'50.00')
    def test_advance_not_double_counted(self):
        r=build_clinic_summary(self.totals())
        self.assertEqual(r['incremental_booking_count'],8)
        self.assertEqual(r['advanced_appointments'],20)
    def test_zero_divisor_is_none(self):
        r=build_clinic_summary(self.totals(available_slots=0,filled_slots=0,
                                             cancelled_slots=0,recovered_cancelled_slots=0,
                                             offers_delivered=0,offers_accepted=0,
                                             net_new_bookings=0))
        self.assertIsNone(r['utilization_pct'])
        self.assertIsNone(r['cancellation_recovery_pct'])
        self.assertIsNone(r['poll_acceptance_pct'])
    def test_overcapacity_rejected(self):
        with self.assertRaises(ValueError):self.totals(filled_slots=101)
    def test_recovery_above_cancelled_rejected(self):
        with self.assertRaises(ValueError):self.totals(recovered_cancelled_slots=11)
    def test_accepted_above_delivered_rejected(self):
        with self.assertRaises(ValueError):self.totals(offers_accepted=31)
    def test_negative_rejected(self):
        with self.assertRaises(ValueError):self.totals(cancelled_slots=-1)
    def test_boolean_rejected(self):
        with self.assertRaises(ValueError):self.totals(net_new_bookings=True)
    def test_invalid_report_type(self):
        with self.assertRaises(TypeError):build_clinic_summary({})

class TestLeadQualification(unittest.TestCase):
    def profile(self,**kw):
        base=dict(specialty='fisioterapia',monthly_inbound_contacts=400,
                  bookable_professionals=5,documented_empty_slots=True,
                  manual_scheduling=True,decision_maker_opted_in=True,uses_existing_calendar=True)
        base.update(kw)
        return ClinicProfile(**base)
    def test_good_fit_can_invite(self):
        r=qualify(self.profile())
        self.assertEqual(r['priority'],'alta')
        self.assertEqual(r['next_action'],'convidar_para_diagnostico')
    def test_no_permission_never_outreach(self):
        r=qualify(self.profile(decision_maker_opted_in=False))
        self.assertEqual(r['next_action'],'aguardar_permissao_de_contato')
        self.assertFalse(r['contact_authorized'])
    def test_low_priority_with_permission(self):
        r=qualify(self.profile(monthly_inbound_contacts=5,documented_empty_slots=False,
                              manual_scheduling=False,bookable_professionals=1,
                              uses_existing_calendar=False))
        self.assertEqual(r['priority'],'baixa')
        self.assertEqual(r['next_action'],'pesquisar_adequacao')
    def test_custom_specialty_must_be_other(self):
        with self.assertRaises(ValueError):self.profile(specialty='cardiologia particular')
    def test_invalid_volume(self):
        with self.assertRaises(ValueError):self.profile(monthly_inbound_contacts=-10)
    def test_profs_not_billing_unit(self):
        self.assertFalse(qualify(self.profile())['customer_acquired'])
    def test_optin_requires_boolean(self):
        with self.assertRaises(ValueError):self.profile(decision_maker_opted_in='yes')
    def test_invalid_input_rejected(self):
        with self.assertRaises(TypeError):qualify({})

if __name__=='__main__':unittest.main()
