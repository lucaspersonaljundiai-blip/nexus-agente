"""Offline multi-clinic preflight coverage; no real provider or patient access."""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
import tempfile
import unittest

from nexus_adaptacao.aggregate_metrics import PeriodTotals
from nexus_adaptacao.availability_contract import CalendarSlot, CalendarView
from nexus_adaptacao.billing import ClinicPlan
from nexus_adaptacao.calendar_source_gate import CalendarSource
from nexus_adaptacao.clinic_access import ClinicOperator
from nexus_adaptacao.clinic_economics import plan_operating_budget
from nexus_adaptacao.five_fronts_operational_gate import (
    assess_fictional_patient_offer, assess_fictional_b2b_demo,
)
from nexus_adaptacao.lead_pipeline import B2BLead
from nexus_adaptacao.lead_qualification import ClinicProfile
from nexus_adaptacao.message_cost_ledger import MessageCostLedger


class OperationalFiveFrontsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.ledger = MessageCostLedger(Path(self.tmp.name) / "costs.db")
        self.now = datetime(2026, 10, 21, 10, 0, tzinfo=timezone(timedelta(hours=-3)))
        self.slots = (
            CalendarSlot("slotA","profA", self.now+timedelta(days=1),
                         self.now+timedelta(days=1,minutes=60)),
            CalendarSlot("slotB","profA", self.now+timedelta(days=2,hours=4),
                         self.now+timedelta(days=2,hours=5)),
        )
        self.view = CalendarView("clinicA",self.now,self.slots)
        self.source = CalendarSource("clinicA","calA","offline_mock","v1",True,self.now)
        self.operator = ClinicOperator("clinicA","manager",True,True)
        self.common = dict(
            operator=self.operator,clinic_id="clinicA",view=self.view,
            source=self.source,allowed_calendar_ids=("calA",),
            ledger=self.ledger,now=self.now,month="2026-10",
            expected_message_cost_brl="0.120000",contact_authorized=True,
        )
        self.profile = ClinicProfile("fisioterapia", 500,3,True,True,True,True)
        self.lead = B2BLead("leadA",stage="diagnosis_completed",
                            business_contact_permission=True,
                            diagnosed_problem=True,readiness_for_pilot=True)
        self.agenda = PeriodTotals(100,60,10,5,8,4,30,2,0)
        plan = ClinicPlan("essencial",Decimal("697.00"),300,Decimal("2.50"))
        self.budget = plan_operating_budget(
            plan=plan,expected_patients=100,expected_messages_per_patient="10",
            provider_per_message_brl="0.003",ai_per_patient_brl="0.20",
            infra_brl="30",support_brl="40",tax_rate="0.05",
            monthly_variable_cost_cap_brl="500")
        self.b2b = dict(operator=self.operator,clinic_id="clinicA",
                        profile=self.profile,lead=self.lead,
                        agenda=self.agenda,financial_budget=self.budget)

    def fund(self, n=1, estimate="0.100000", cap="1.000000"):
        return self.ledger.reserve(
            clinic_id="clinicA",month="2026-10",
            intent_id="op-"+format(n,"032x"),estimated_brl=estimate,
            monthly_cap_brl=cap)

    def patient(self, **changes):
        args=self.common.copy()
        args.update(changes)
        return assess_fictional_patient_offer(**args)

    def clinic(self, **changes):
        args=self.b2b.copy()
        args.update(changes)
        return assess_fictional_b2b_demo(**args)

    def test_no_monthly_budget_config_blocks_without_offers(self):
        result=self.patient()
        self.assertEqual(result["blockers"],["budget_not_ready"])
        self.assertIsNone(result["mock_menu"])

    def test_ready_day_first_menu_is_fictional_only(self):
        self.fund()
        out=self.patient()
        self.assertTrue(out["fictional_options_may_be_displayed"])
        self.assertIsInstance(out["mock_menu"],dict)
        self.assertFalse(out["real_contact_permitted_by_this_module"])
        self.assertTrue(out["separate_explicit_booking_confirmation_required"])
        self.assertEqual(out["outbound_messages_sent"],0)
        self.assertEqual(out["google_events_written"],0)
        self.assertEqual(out["patients_billed"],0)
        self.assertTrue(out["budget_checked_not_reserved"])

    def test_time_first_menu(self):
        self.fund()
        out=self.patient(priority="time")
        self.assertTrue(out["fictional_options_may_be_displayed"])
        self.assertEqual(out["request_kind"],"new_booking")

    def test_no_preference_offers_all_synthetic_slots(self):
        self.fund()
        out=self.patient(priority="any")
        self.assertEqual(set(out["mock_menu"]["slot_ids"]),{"slotA","slotB"})
        self.assertTrue(out["simulation_only"])

    def test_specific_day_selection_presents_matching_slot(self):
        self.fund()
        out=self.patient(priority="day",chosen="day:2026-10-22")
        self.assertEqual(out["mock_menu"]["slot_ids"],["slotA"])

    def test_specific_time_selection_presents_matching_day(self):
        self.fund()
        out=self.patient(priority="time",chosen="time:14:00")
        self.assertEqual(out["mock_menu"]["slot_ids"],["slotB"])

    def test_new_booking_unmatched_day_never_claims_an_offer(self):
        self.fund()
        out=self.patient(priority="day",chosen="day:2026-10-31")
        self.assertFalse(out["fictional_options_may_be_displayed"])
        self.assertEqual(out["blockers"],["selected_preference_has_no_mock_slots"])
        self.assertIsNone(out["mock_menu"])
        self.assertEqual(out["outbound_messages_sent"],0)

    def test_new_booking_unmatched_time_never_claims_an_offer(self):
        self.fund()
        out=self.patient(priority="time",chosen="time:22:00")
        self.assertFalse(out["fictional_options_may_be_displayed"])
        self.assertEqual(out["blockers"],["selected_preference_has_no_mock_slots"])
        self.assertIsNone(out["mock_menu"])

    def test_cancellation_without_durable_proof_is_blocked(self):
        self.fund()
        out=self.patient(priority="any",request_kind="cancelled_slot")
        self.assertFalse(out["fictional_options_may_be_displayed"])
        self.assertEqual(out["blockers"],["verified_cancellation_bridge_required"])
        self.assertEqual(out["google_events_written"],0)

    def test_patient_consent_missing_blocks_before_options(self):
        self.fund()
        out=self.patient(contact_authorized=False)
        self.assertEqual(out["blockers"],["patient_contact_not_permitted"])
        self.assertNotIn("budget_remaining_brl",out)

    def test_paused_operator_blocks_without_budget_read(self):
        self.fund()
        out=self.patient(operator=replace(self.operator,emergency_paused=True))
        self.assertEqual(out["blockers"],["operator_not_authorized"])

    def test_expired_session_denied(self):
        self.fund()
        out=self.patient(operator=replace(self.operator,session_fresh_upstream=False))
        self.assertEqual(out["blockers"],["operator_not_authorized"])

    def test_unauthenticated_denied(self):
        self.fund()
        out=self.patient(operator=replace(self.operator,authenticated_upstream=False))
        self.assertEqual(out["blockers"],["operator_not_authorized"])

    def test_staff_professional_cannot_offer_via_reception_gate(self):
        self.fund()
        out=self.patient(operator=replace(self.operator,role="professional"))
        self.assertEqual(out["blockers"],["operator_not_authorized"])

    def test_reception_can_review_mock_slots(self):
        self.fund()
        out=self.patient(operator=replace(self.operator,role="reception"))
        self.assertTrue(out["fictional_options_may_be_displayed"])
        self.assertFalse(out["real_contact_permitted_by_this_module"])

    def test_cross_clinic_operator_denied(self):
        self.fund()
        with self.assertRaises(PermissionError):
            self.patient(operator=ClinicOperator("clinicB","manager",True,True))

    def test_cross_clinic_calendar_denied(self):
        self.fund()
        with self.assertRaises(PermissionError):
            self.patient(view=CalendarView("clinicB",self.now,self.slots))

    def test_revoked_source_denied(self):
        self.fund()
        with self.assertRaises(PermissionError):
            self.patient(source=replace(self.source,revoked=True))

    def test_unlisted_calendar_denied(self):
        self.fund()
        with self.assertRaises(PermissionError):
            self.patient(allowed_calendar_ids=("calOther",))

    def test_false_calendar_attestation_denied(self):
        self.fund()
        with self.assertRaises(PermissionError):
            self.patient(source=replace(self.source,read_scope_attested=False))

    def test_purported_real_google_source_rejected(self):
        self.fund()
        with self.assertRaises(PermissionError):
            self.patient(source=replace(self.source,provider="google"))

    def test_stale_calendar_denied(self):
        self.fund()
        with self.assertRaises(ValueError):
            self.patient(now=self.now+timedelta(minutes=6))

    def test_no_available_slots_blocks(self):
        self.fund()
        out=self.patient(view=CalendarView("clinicA",self.now,()))
        self.assertEqual(out["blockers"],["no_mock_slots"])

    def test_cap_reached_blocks(self):
        self.fund(estimate="0.950000")
        out=self.patient(expected_message_cost_brl="0.120000")
        self.assertEqual(out["blockers"],["internal_cost_cap_reached"])

    def test_exact_remaining_cost_allows_mock_ui(self):
        self.fund(estimate="0.880000")
        self.assertTrue(self.patient()["fictional_options_may_be_displayed"])

    def test_unknown_provider_delivery_quarantines_further_choices(self):
        self.fund()
        self.ledger.hold_uncertain(
            clinic_id="clinicA",intent_id="op-"+format(1,"032x"))
        out=self.patient()
        self.assertEqual(out["blockers"],["budget_not_ready"])

    def test_actual_overspend_blocks_future_mock_offers(self):
        self.fund()
        self.ledger.settle(
            clinic_id="clinicA",intent_id="op-"+format(1,"032x"),
            actual_brl="3.000000",authenticated_receipt=True)
        self.assertEqual(self.patient()["blockers"],["budget_not_ready"])

    def test_wrong_cost_month_denied(self):
        self.fund()
        with self.assertRaises(ValueError):
            self.patient(month="2026-11")

    def test_invalid_estimated_costs_denied(self):
        self.fund()
        for value in (0,-1,"NaN",True,"0.0000001","infinity"):
            with self.subTest(value=value),self.assertRaises(ValueError):
                self.patient(expected_message_cost_brl=value)

    def test_invalid_contact_flag_denied(self):
        self.fund()
        for value in (1,0,None,"true"):
            with self.subTest(value=value),self.assertRaises(ValueError):
                self.patient(contact_authorized=value)

    def test_invalid_priority_and_choice_denied(self):
        self.fund()
        for selection in ({"priority":"week"}, {"chosen":"day:bad"},
                          {"priority":"any","chosen":"day:2026-10-22"},
                          {"priority":"time","chosen":"time:99:00"}):
            with self.subTest(selection=selection),self.assertRaises(ValueError):
                self.patient(**selection)

    def test_budget_check_does_not_add_new_intents(self):
        self.fund()
        before=self.ledger.month_summary(clinic_id="clinicA",month="2026-10")
        for _ in range(3):
            self.patient()
        after=self.ledger.month_summary(clinic_id="clinicA",month="2026-10")
        self.assertEqual(before,after)

    def test_valid_b2b_demo_remains_non_contact(self):
        out=self.clinic()
        self.assertTrue(out["fictional_demo_may_be_reviewed"])
        self.assertEqual(out["business_contacts_sent"],0)
        self.assertEqual(out["contracts_created"],0)
        self.assertFalse(out["production_approved"])
        self.assertEqual(out["clinic_subscription_unit"],
                         "one_clinic_plus_unique_patients_served")

    def test_b2b_denied_without_permission(self):
        out=self.clinic(lead=replace(self.lead,business_contact_permission=False))
        self.assertFalse(out["fictional_demo_may_be_reviewed"])
        self.assertIn("b2b_contact_not_permitted",out["blockers"])

    def test_b2b_denied_without_decision_maker_optin(self):
        out=self.clinic(profile=replace(self.profile,decision_maker_opted_in=False))
        self.assertIn("b2b_contact_not_permitted",out["blockers"])

    def test_b2b_identified_not_ready_even_with_premature_flags(self):
        out=self.clinic(lead=replace(self.lead,stage="identified"))
        self.assertFalse(out["fictional_demo_may_be_reviewed"])
        self.assertIn("crm_not_at_demo_stage",out["blockers"])

    def test_b2b_disqualified_and_contracted_are_terminal(self):
        for state in ("disqualified","contracted"):
            with self.subTest(state=state):
                out=self.clinic(lead=replace(self.lead,stage=state))
                self.assertFalse(out["fictional_demo_may_be_reviewed"])

    def test_b2b_cost_review_blocks(self):
        budget=dict(self.budget,review_required=True)
        out=self.clinic(financial_budget=budget)
        self.assertIn("financial_review_required",out["blockers"])

    def test_b2b_unqualified_diagnosis_blocks(self):
        out=self.clinic(lead=replace(self.lead,diagnosed_problem=False))
        self.assertIn("pilot_not_qualified",out["blockers"])

    def test_b2b_reception_not_authorized_for_sales(self):
        out=self.clinic(operator=replace(self.operator,role="reception"))
        self.assertEqual(out["blockers"],["sales_role_not_authorized"])

    def test_b2b_paused_operator_blocked(self):
        out=self.clinic(operator=replace(self.operator,emergency_paused=True))
        self.assertEqual(out["blockers"],["operator_not_authorized"])

    def test_b2b_budget_cannot_invoice(self):
        with self.assertRaises(ValueError):
            self.clinic(financial_budget=dict(self.budget,does_not_invoice=False))

    def test_b2b_ledger_is_independent_from_crm(self):
        self.fund()
        self.assertTrue(self.clinic()["fictional_demo_may_be_reviewed"])
        self.assertEqual(self.ledger.month_summary(
            clinic_id="clinicA",month="2026-10")["patients_billed"],0)


if __name__=="__main__":
    unittest.main()
