"""NEXUS five-front signed polls and mock-pilot readiness regression.

All records and secrets are manufactured for offline tests. No real users,
Google Calendars, Meta apps, accounts, or invoices are touched.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from nexus_adaptacao.aggregate_metrics import PeriodTotals
from nexus_adaptacao.availability_contract import CalendarSlot, CalendarView
from nexus_adaptacao.billing import ClinicPlan
from nexus_adaptacao.calendar_source_gate import CalendarSource
from nexus_adaptacao.channel_presentation import MenuChoice, plan_interactive_menu
from nexus_adaptacao.clinic_economics import plan_operating_budget
from nexus_adaptacao.five_fronts_preflight import assess_five_fronts_pilot_preflight
from nexus_adaptacao.interactive_menu_context import (
    seal_menu_context, validate_menu_context,
)
from nexus_adaptacao.lead_pipeline import B2BLead
from nexus_adaptacao.lead_qualification import ClinicProfile

NOW = datetime(2026, 10, 21, 13, tzinfo=timezone.utc)
KEY = b"made-up-only-hmac-key-32-bytes-or-more"
CLINIC = "clinic_fictional"
REFERENCE = "fictional_contact_42"
PLANS = {
    "essencial": ClinicPlan("essencial", Decimal("697.00"), 300, Decimal("2.50")),
    "avancado": ClinicPlan("avancado", Decimal("1197.00"), 800, Decimal("1.80")),
}


def quick_menu():
    return plan_interactive_menu("Em qual dia prefere atendimento?", (
        MenuChoice("day:1", "Segunda"), MenuChoice("day:2", "Terça"),
        MenuChoice("day:3", "Quarta"),
    ))


def many_menu(page=0):
    return plan_interactive_menu("Escolha uma das opções visíveis", tuple(
        MenuChoice(f"option:{i}", f"Dia {i}") for i in range(14)), page=page)


def menu_token(menu=None, **options):
    args = dict(menu=menu if menu is not None else quick_menu(),
                clinic_id=CLINIC, contact_reference=REFERENCE,
                issued_at=NOW, secret=KEY)
    args.update(options)
    return seal_menu_context(**args)


def verify(token, menu=None, reply_id="day:1", **options):
    args = dict(token=token, menu=menu if menu is not None else quick_menu(),
                reply_id=reply_id, clinic_id=CLINIC,
                contact_reference=REFERENCE, now=NOW+timedelta(seconds=30),
                secret=KEY)
    args.update(options)
    return validate_menu_context(**args)


def fictitious_budget(**overrides):
    params = dict(plan=PLANS["essencial"], expected_patients=150,
                  expected_messages_per_patient="5",
                  provider_per_message_brl=".01", ai_per_patient_brl=".05",
                  infra_brl="10", support_brl="25", tax_rate=".1",
                  monthly_variable_cost_cap_brl="100")
    params.update(overrides)
    return plan_operating_budget(**params)


def preflight(**changes):
    view = CalendarView(CLINIC, NOW, (
        CalendarSlot("slot_one", "doctor_one",
                     NOW+timedelta(hours=2), NOW+timedelta(hours=3)),
    ))
    source = CalendarSource(CLINIC, "calendar_fictional", "offline_mock",
                            "revision1", True, NOW, False)
    lead = B2BLead("business_fictional", stage="diagnosis_completed",
                   business_contact_permission=True,
                   diagnosed_problem=True, readiness_for_pilot=True)
    profile = ClinicProfile("fisioterapia", 250, 3, True, True, True, True)
    params = dict(clinic_id=CLINIC, view=view, source=source,
                  allowed_calendar_ids=("calendar_fictional",), profile=profile,
                  lead=lead,
                  agenda_totals=PeriodTotals(100, 60, 10, 5, 20, 10, 6, 4, 2),
                  budget=fictitious_budget(), plans=PLANS,
                  cost_assumptions={
                      "provider_per_message_brl": ".01", "ai_per_patient_brl": ".05",
                      "infra_brl": "10", "support_brl": "25", "tax_rate": ".1",
                      "monthly_variable_cost_cap_brl": "100",
                  },
                  average_messages_per_patient="5",
                  stressed_messages_per_patient="40", now=NOW)
    params.update(changes)
    return assess_five_fronts_pilot_preflight(**params)


class SignedMenuTests(unittest.TestCase):
    def test_buttons_are_bound_to_clinic_and_contact(self):
        result=verify(menu_token())
        self.assertEqual(result["action"],"select_only")
        self.assertEqual(result["choice_id"],"day:1")
        self.assertTrue(result["requires_second_click"])
        self.assertFalse(result["booking_confirmed"])
        self.assertFalse(result["message_sent_here"])

    def test_pagination_navigation_is_not_a_booking(self):
        menu=many_menu(page=0)
        token=menu_token(menu)
        result=verify(token, menu, menu["navigation_ids"]["next"])
        self.assertEqual(result["action"],"refresh_menu")
        self.assertEqual(result["page"],1)
        self.assertFalse(result["booking_confirmed"])
        self.assertFalse(result["requires_second_click"])

    def test_visible_page_selection_is_allowed_only_as_first_click(self):
        menu=many_menu(page=1)
        result=verify(menu_token(menu), menu, menu["choice_ids"][0])
        self.assertEqual(result["action"],"select_only")
        self.assertTrue(result["requires_second_click"])

    def test_cross_clinic_rejected(self):
        with self.assertRaises(PermissionError):
            verify(menu_token(),clinic_id="other_clinic")

    def test_cross_contact_rejected(self):
        with self.assertRaises(PermissionError):
            verify(menu_token(),contact_reference="other_contact")

    def test_changed_menu_question_rejected(self):
        menu=quick_menu()
        token=menu_token(menu)
        modified=deepcopy(menu)
        modified["body"]="Alteração não assinada"
        with self.assertRaises(PermissionError):
            verify(token, modified)

    def test_changed_menu_page_rejected(self):
        menu=many_menu(page=0)
        with self.assertRaises(PermissionError):
            verify(menu_token(menu),many_menu(page=1),"option:9")

    def test_changed_options_rejected(self):
        menu=quick_menu()
        edited=deepcopy(menu)
        edited["choice_ids"][0]="day:99"
        edited["buttons"][0]["id"]="day:99"
        with self.assertRaises(PermissionError):
            verify(menu_token(menu),edited)

    def test_changed_button_label_is_rejected(self):
        menu=quick_menu()
        token=menu_token(menu)
        edited=deepcopy(menu)
        edited["buttons"][0]["title"]="Quinta"
        with self.assertRaises(PermissionError):
            verify(token, edited)

    def test_changed_list_label_is_rejected(self):
        menu=many_menu(page=0)
        token=menu_token(menu)
        edited=deepcopy(menu)
        edited["sections"][0]["rows"][0]["title"]="Dia diferente"
        with self.assertRaises(PermissionError):
            verify(token, edited, "option:0")

    def test_menu_claiming_send_completed_is_rejected(self):
        menu=quick_menu()
        menu["send_performed"]=True
        with self.assertRaises(ValueError):
            menu_token(menu)

    def test_manipulated_button_mapping_rejected_before_sealing(self):
        menu=quick_menu()
        menu["buttons"][0]["id"]="different_id"
        with self.assertRaises(ValueError):
            menu_token(menu)

    def test_offpage_reply_rejected(self):
        menu=many_menu(page=0)
        with self.assertRaises(ValueError):
            verify(menu_token(menu),menu,"option:12")

    def test_tampered_token_rejected(self):
        token=menu_token()
        changed=token[:-1]+("0" if token[-1]!="0" else "1")
        with self.assertRaises(PermissionError):
            verify(changed)

    def test_expired_token_rejected(self):
        with self.assertRaises(ValueError):
            verify(menu_token(),now=NOW+timedelta(minutes=5))

    def test_before_issuance_rejected(self):
        with self.assertRaises(ValueError):
            verify(menu_token(),now=NOW-timedelta(seconds=1))

    def test_wrong_secret_rejected(self):
        with self.assertRaises(PermissionError):
            verify(menu_token(),secret=b"an-entirely-different-32-byte-secret-xx")

    def test_short_secret_rejected(self):
        with self.assertRaises(ValueError):
            menu_token(secret=b"short")

    def test_zero_lifetime_rejected(self):
        with self.assertRaises(ValueError):
            menu_token(lifetime_seconds=0)

    def test_boolean_lifetime_rejected(self):
        with self.assertRaises(ValueError):
            menu_token(lifetime_seconds=True)

    def test_no_claim_of_provider_verified_or_single_use(self):
        result=verify(menu_token())
        self.assertFalse(result["external_provider_verified_here"])
        self.assertFalse(result["single_use_guaranteed"])

    def test_menu_claiming_booking_performed_rejected(self):
        menu=quick_menu()
        menu["booking_performed"]=True
        with self.assertRaises(ValueError):
            menu_token(menu)


class FictionalPreflightTests(unittest.TestCase):
    def test_ready_fictional_demo_does_not_authorize_real_pilot(self):
        r=preflight()
        self.assertTrue(r["fictional_demo_may_be_presented_for_human_review"])
        self.assertEqual(r["mock_demo_blockers"],[])
        self.assertFalse(r["real_pilot_authorized"])
        self.assertEqual(r["technical_production_gates_passed"],0)
        self.assertEqual(r["technical_production_gates_total"],9)
        self.assertTrue(r["requires_human_approval"])

    def test_still_zero_real_world_activity(self):
        r=preflight()
        self.assertEqual(r["provider_actions"],0)
        self.assertEqual(r["appointments_created"],0)
        self.assertEqual(r["patients_invoiced"],0)
        self.assertFalse(r["proposal_to_contact_sent"])

    def test_identified_lead_cannot_skip_funnel(self):
        lead=B2BLead("business_fictional", stage="identified",business_contact_permission=True,
                     diagnosed_problem=True,readiness_for_pilot=True)
        r=preflight(lead=lead)
        self.assertIn("crm_stage_not_ready",r["mock_demo_blockers"])
        self.assertFalse(r["fictional_demo_may_be_presented_for_human_review"])

    def test_contracted_clinic_cannot_be_prospected_again(self):
        lead=B2BLead("business_fictional",stage="contracted",business_contact_permission=True,
                     diagnosed_problem=True,readiness_for_pilot=True)
        r=preflight(lead=lead)
        self.assertIn("crm_stage_not_ready",r["mock_demo_blockers"])
        self.assertFalse(r["fictional_demo_may_be_presented_for_human_review"])

    def test_no_optin_blocks_demonstration(self):
        lead=B2BLead("business_fictional",stage="diagnosis_completed",
                     business_contact_permission=False,diagnosed_problem=True,
                     readiness_for_pilot=True)
        r=preflight(lead=lead)
        self.assertIn("business_contact_not_permitted",r["mock_demo_blockers"])

    def test_no_commercial_diagnosis_blocks(self):
        lead=B2BLead("business_fictional",stage="diagnosis_completed",
                     business_contact_permission=True,diagnosed_problem=False,
                     readiness_for_pilot=True)
        r=preflight(lead=lead)
        self.assertIn("commercial_diagnosis_not_ready",r["mock_demo_blockers"])

    def test_no_available_slots_blocks(self):
        r=preflight(view=CalendarView(CLINIC,NOW,()))
        self.assertIn("no_mock_slots",r["mock_demo_blockers"])

    def test_financial_risk_blocks(self):
        r=preflight(budget=fictitious_budget(monthly_variable_cost_cap_brl="1"))
        self.assertIn("financial_review_required",r["mock_demo_blockers"])

    def test_stress_risk_blocks_even_if_normal_budget_ok(self):
        r=preflight(cost_assumptions={
            "provider_per_message_brl": "10", "ai_per_patient_brl": ".05",
            "infra_brl": "10", "support_brl": "25", "tax_rate": ".1",
            "monthly_variable_cost_cap_brl": "100",
        })
        self.assertIn("financial_review_required",r["mock_demo_blockers"])

    def test_cross_tenant_schedule_rejected(self):
        with self.assertRaises(PermissionError):
            preflight(view=CalendarView("another_clinic",NOW,()))

    def test_claimed_google_source_rejected(self):
        source=CalendarSource(CLINIC,"calendar_fictional","google",
                              "rev1",True,NOW,False)
        with self.assertRaises(PermissionError):
            preflight(source=source)

    def test_plan_not_in_catalog_rejected(self):
        with self.assertRaises(ValueError):
            preflight(plans={"avancado":PLANS["avancado"]})

    def test_no_unauthorized_pii_returned(self):
        r=preflight()
        self.assertNotIn("business_fictional",str(r))
        self.assertNotIn("fictional_contact_42",str(r))
        self.assertFalse(r["security_screen"]["operator_identity_verified"])


if __name__=="__main__":
    unittest.main()
