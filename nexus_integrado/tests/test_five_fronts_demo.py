"""Focused, fictional five-front tests; no credentials, network or clinical data."""
from __future__ import annotations

import sys
import unittest
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from nexus_adaptacao.aggregate_metrics import PeriodTotals
from nexus_adaptacao.availability_contract import CalendarSlot, CalendarView
from nexus_adaptacao.billing import ClinicPlan
from nexus_adaptacao.calendar_source_gate import CalendarSource
from nexus_adaptacao.clinic_economics import plan_operating_budget
from nexus_adaptacao.five_fronts_demo import coordinate_fictional_demo
from nexus_adaptacao.lead_pipeline import B2BLead
from nexus_adaptacao.lead_qualification import ClinicProfile
from nexus_adaptacao.pilot_decision import decide_fictional_pilot

NOW = datetime(2026, 10, 21, 13, 0, tzinfo=timezone.utc)
PLAN = ClinicPlan("exemplo_ficticio", Decimal("500.00"), 200, Decimal("2.00"))


def budget(**overrides):
    args = dict(plan=PLAN, expected_patients=150,
                expected_messages_per_patient="5",
                provider_per_message_brl="0.01", ai_per_patient_brl="0.05",
                infra_brl="10", support_brl="25", tax_rate=".1",
                monthly_variable_cost_cap_brl="100")
    args.update(overrides)
    return plan_operating_budget(**args)


def lead(**overrides):
    args = dict(lead_id="clinica-demo-01", business_contact_permission=True,
                diagnosed_problem=True, readiness_for_pilot=True)
    args.update(overrides)
    return B2BLead(**args)


def profile(**overrides):
    args = dict(specialty="fisioterapia", monthly_inbound_contacts=250,
                bookable_professionals=3, documented_empty_slots=True,
                manual_scheduling=True, decision_maker_opted_in=True,
                uses_existing_calendar=True)
    args.update(overrides)
    return ClinicProfile(**args)


def totals():
    return PeriodTotals(100, 60, 20, 5, 20, 7, 10, 3, 2)


def view(*, clinic_id="clinica01", empty=False, fetched_at=NOW):
    slots = () if empty else (CalendarSlot("slot1", "professional1",
                      NOW + timedelta(hours=2), NOW + timedelta(hours=3)),)
    return CalendarView(clinic_id, fetched_at, slots)


def source(*, clinic_id="clinica01", provider="offline_mock",
           revoked=False, synced_at=NOW):
    return CalendarSource(clinic_id, "agenda_teste", provider, "rev01",
                          True, synced_at, revoked)


def coordinate(**overrides):
    args = dict(clinic_id="clinica01", view=view(), source=source(),
                allowed_calendar_ids=("agenda_teste",), profile=profile(),
                lead=lead(), agenda_totals=totals(), budget=budget(), now=NOW)
    args.update(overrides)
    return coordinate_fictional_demo(**args)


class FiveFrontsCoordinationTests(unittest.TestCase):
    def test_all_five_fronts_are_reported_without_real_actions(self):
        result = coordinate()
        self.assertEqual(result["mode"], "offline_fictional_read_only")
        self.assertTrue(all(key in result for key in
                            ("security", "agenda", "integrations", "billing", "acquisition")))
        self.assertFalse(result["real_world_actions_performed"])
        self.assertFalse(result["production_approved"])
        self.assertFalse(result["security"]["patient_data_used"])
        self.assertFalse(result["security"]["actual_operator_auth_verified"])
        self.assertEqual(result["agenda"]["appointments_written"], 0)
        self.assertEqual(result["integrations"]["external_calls_made"], 0)
        self.assertEqual(result["billing"]["patients_billed"], 0)
        self.assertFalse(result["billing"]["invoice_issued"])
        self.assertFalse(result["acquisition"]["contact_sent"])

    def test_priority_menu_is_only_a_preference_not_booking(self):
        data = coordinate()["agenda"]["preference_menu"]
        self.assertEqual(data["kind"], "button")
        self.assertFalse(data["booking_performed"])
        self.assertTrue(data["must_refresh_before_confirmation"])

    def test_ready_lead_gets_only_mock_demo_suggestion(self):
        data = coordinate()
        self.assertEqual(data["acquisition"]["suggested_next_action"],
                         "oferecer_demo_ficticia_sem_dados_reais")
        self.assertFalse(data["acquisition"]["pilot_activated"])

    def test_zero_slots_blocks_hands_on_demo(self):
        data = coordinate(view=view(empty=True))
        self.assertEqual(data["agenda"]["mock_slots_available"], 0)
        self.assertEqual(data["agenda"]["preference_menu"]["kind"], "no_availability")
        self.assertEqual(data["acquisition"]["suggested_next_action"],
                         "preparar_horarios_ficticios_para_demo")

    def test_revoked_calendar_rejected(self):
        with self.assertRaises(PermissionError):
            coordinate(source=source(revoked=True))

    def test_cross_tenant_calendar_rejected(self):
        with self.assertRaises(PermissionError):
            coordinate(view=view(clinic_id="another-clinic"))

    def test_unknown_calendar_rejected(self):
        with self.assertRaises(PermissionError):
            coordinate(allowed_calendar_ids=("different_calendar",))

    def test_stale_calendar_rejected(self):
        with self.assertRaises(ValueError):
            coordinate(view=view(fetched_at=NOW - timedelta(minutes=7)),
                       source=source(synced_at=NOW - timedelta(minutes=7)))

    def test_claimed_google_source_is_not_a_real_integration(self):
        with self.assertRaises(PermissionError):
            coordinate(source=source(provider="google"))

    def test_unverified_economic_input_is_rejected(self):
        bad = budget()
        bad["does_not_invoice"] = False
        with self.assertRaises(ValueError):
            coordinate(budget=bad)

    def test_financial_risk_blocks_commercial_offer(self):
        result = coordinate(budget=budget(monthly_variable_cost_cap_brl="1"))
        self.assertTrue(result["billing"]["financial_review_required"])
        self.assertEqual(result["acquisition"]["suggested_next_action"],
                         "revisar_custos_antes_da_proposta")

    def test_without_business_permission_no_contact(self):
        result = coordinate(lead=lead(business_contact_permission=False))
        self.assertEqual(result["acquisition"]["suggested_next_action"],
                         "aguardar_consentimento_empresarial")

    def test_without_decision_maker_optin_no_contact(self):
        result = coordinate(profile=profile(decision_maker_opted_in=False))
        self.assertEqual(result["acquisition"]["suggested_next_action"],
                         "aguardar_consentimento_empresarial")

    def test_disqualified_lead_overrides_previous_opt_in(self):
        result = coordinate(lead=lead(stage="disqualified"))
        self.assertEqual(result["acquisition"]["suggested_next_action"],
                         "nao_contatar_lead_desqualificado")

    def test_contracted_customer_is_not_prospected_again(self):
        result = coordinate(lead=lead(stage="contracted"))
        self.assertEqual(result["acquisition"]["suggested_next_action"],
                         "cliente_ja_contratado_sem_prospeccao")

    def test_terminal_lead_guard_also_applies_to_existing_direct_caller(self):
        result = decide_fictional_pilot(profile=profile(), lead=lead(stage="disqualified"),
                                        agenda=totals(), budget=budget())
        self.assertEqual(result["suggested_next_action"],
                         "nao_contatar_lead_desqualificado")

    def test_output_does_not_alias_budget_warning_list(self):
        assumptions = budget(monthly_variable_cost_cap_brl="1")
        result = coordinate(budget=assumptions)
        assumptions["warning_codes"].append("modified_later")
        self.assertNotIn("modified_later", result["billing"]["warning_codes"])


if __name__ == "__main__":
    unittest.main()
