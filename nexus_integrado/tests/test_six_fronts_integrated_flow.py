"""Six-front real module composition in a no-provider-actions offline clinic.

Unlike isolated mocked gate outputs, this test constructs typed clinic, CRM,
economics, schedule, an actual SQLite cost ledger and a clinician panel report.
No real patient, Google OAuth, WhatsApp, billing invoice or outbound contact.
"""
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
from nexus_adaptacao.lead_pipeline import B2BLead
from nexus_adaptacao.lead_qualification import ClinicProfile
from nexus_adaptacao.message_cost_ledger import MessageCostLedger
from nexus_adaptacao.lead_tenant_binding import (
    seal_mock_lead_scope, validate_mock_lead_scope,
)
from nexus_adaptacao.six_fronts_integrated_flow import (
    assess_integrated_six_fronts_offline,
)

NOW = datetime(2026, 10, 21, 10, tzinfo=timezone(timedelta(hours=-3)))
MOCK_B2B_KEY=b"fictional-tenant-lead-hmac-test-secret-"+b"k"*32
PLAN=ClinicPlan("essencial",Decimal("697.00"),300,Decimal("2.50"))
COSTS=dict(
    provider_per_message_brl=".01",ai_per_patient_brl=".05",
    infra_brl="10",support_brl="25",tax_rate=".1",
    monthly_variable_cost_cap_brl="100",
)


def clinician():
    summary={"motivo":"Avaliação sintética sigilosa",
             "retorno":"Não","exames":"Ultrassom de teste"}
    return {
        "demo_only":True,"status":"pronto","coleta_pendente":[],
        "resumo_whatsapp":dict(summary),
        "painel":{
            "resumo":dict(summary),
            "historico":{"consultas_realizadas":3,"consultas_canceladas":1},
            "consultas":[],"observacoes":[{"texto":"nota médica secreta"}],
            "convenio":{"operadora":"convenio ficticio"},
        },
        "paciente_contato":"nao_publicar_contato",
    }


class EndToEndSixFrontsTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.ledger=MessageCostLedger(Path(temp.name)/"budget.sqlite")
        self.ledger.reserve(
            clinic_id="clinicA",month="2026-10",
            intent_id="op-"+"1"*32,
            estimated_brl="0.020000",monthly_cap_brl="1.000000")
        view=CalendarView(
            "clinicA",NOW,(
                CalendarSlot("slotA","prof1",
                    NOW+timedelta(days=1),NOW+timedelta(days=1,hours=1)),
                CalendarSlot("slotB","prof1",
                    NOW+timedelta(days=2,hours=2),
                    NOW+timedelta(days=2,hours=3)),
            ))
        source=CalendarSource("clinicA","calendarA","offline_mock","rev1",True,NOW)
        self.params={
            "clinic_id":"clinicA","view":view,"source":source,
            "allowed_calendar_ids":("calendarA",),
            "profile":ClinicProfile("fisioterapia",250,3,True,True,True,True),
            "lead":B2BLead("leadA",stage="diagnosis_completed",
                           business_contact_permission=True,
                           diagnosed_problem=True,readiness_for_pilot=True),
            "agenda_totals":PeriodTotals(100,60,10,5,20,10,6,4,2),
            "budget":plan_operating_budget(
                plan=PLAN,expected_patients=150,
                expected_messages_per_patient="5",**COSTS),
            "plans":{"essencial":PLAN},
            "cost_assumptions":dict(COSTS),
            "average_messages_per_patient":"5",
            "stressed_messages_per_patient":"40",
            "now":NOW,
        }
        self.operator=ClinicOperator("clinicA","owner",True,True)
        self.briefing=clinician()

    def check(self, *, config=None, view=None, **kwargs):
        options=dict(
            fictional_preflight_args=config if config is not None else self.params,
            clinician_briefing_view=view if view is not None else self.briefing,
            operator=self.operator,internal_cost_ledger=self.ledger,
            month="2026-10",estimated_patient_message_brl="0.030000",
            patient_contact_authorized=True,priority="day",
            mock_lead_scope_secret=MOCK_B2B_KEY,
            mock_lead_scope_token=seal_mock_lead_scope(
                clinic_id="clinicA",
                lead_id=self.params["lead"].lead_id,
                now=NOW,
                secret=MOCK_B2B_KEY),
        )
        options.update(kwargs)
        return assess_integrated_six_fronts_offline(**options)

    def with_field(self, key, value):
        return {**self.params,key:value}

    def test_01_real_six_modules_agree_to_fictional_day_poll(self):
        out=self.check()
        self.assertTrue(out["fictional_integrated_review_ready"])
        self.assertEqual(len(out["workstreams"]),6)
        self.assertEqual(out["mock_poll"]["choice_ids"],[
            "day:2026-10-22","day:2026-10-23"])
        self.assertTrue(out["three_field_briefing_valid"])
        self.assertTrue(out["briefing_answers_complete"])

    def test_02_patient_day_click_shows_only_matching_slots(self):
        out=self.check(chosen="day:2026-10-22")
        self.assertTrue(out["fictional_integrated_review_ready"])
        self.assertEqual(out["mock_poll"]["slot_ids"],["slotA"])
        self.assertTrue(out["mock_poll"]["requires_separate_confirmation"])

    def test_03_patient_time_preference_show_times_instead_of_days(self):
        out=self.check(priority="time")
        self.assertEqual(out["mock_poll"]["choice_ids"],["time:10:00","time:12:00"])

    def test_04_time_choice_returns_days_with_matching_time(self):
        out=self.check(priority="time",chosen="time:12:00")
        self.assertEqual(out["mock_poll"]["slot_ids"],["slotB"])

    def test_05_no_preference_shows_both_fictional_options(self):
        out=self.check(priority="any")
        self.assertEqual(set(out["mock_poll"]["slot_ids"]),{"slotA","slotB"})

    def test_06_unknown_day_does_not_offer_empty_poll(self):
        out=self.check(chosen="day:2026-12-31")
        self.assertFalse(out["fictional_integrated_review_ready"])
        self.assertIsNone(out["mock_poll"])
        self.assertIn("selected_preference_has_no_mock_slots",out["blockers"])

    def test_07_no_patient_contact_permission_blocks_all(self):
        out=self.check(patient_contact_authorized=False)
        self.assertFalse(out["fictional_integrated_review_ready"])
        self.assertIn("patient_contact_not_permitted",out["blockers"])
        self.assertIsNone(out["mock_poll"])

    def test_08_unapproved_business_lead_blocks_patient_poll(self):
        lead=replace(self.params["lead"],business_contact_permission=False)
        out=self.check(config=self.with_field("lead",lead))
        self.assertFalse(out["fictional_integrated_review_ready"])
        self.assertIn("business_contact_not_permitted",out["blockers"])
        self.assertIsNone(out["mock_poll"])

    def test_09_financial_assumptions_mismatch_blocks_demo(self):
        altered=dict(self.params["budget"],monthly_revenue_brl="123456")
        out=self.check(config=self.with_field("budget",altered))
        self.assertIn("financial_assumptions_mismatch",out["blockers"])
        self.assertIsNone(out["mock_poll"])

    def test_10_finite_cost_budget_is_required_for_fictional_poll(self):
        self.ledger.hold_uncertain(clinic_id="clinicA",intent_id="op-"+"1"*32)
        out=self.check()
        self.assertIn("budget_not_ready",out["blockers"])
        self.assertIsNone(out["mock_poll"])

    def test_11_cost_overrun_blocks_without_affecting_b2b_optin(self):
        self.ledger.settle(clinic_id="clinicA",intent_id="op-"+"1"*32,
                           actual_brl="2.000000",authenticated_receipt=True)
        out=self.check()
        self.assertIn("budget_not_ready",out["blockers"])
        self.assertTrue(out["b2b_demo_consented"])
        self.assertFalse(out["fictional_integrated_review_ready"])

    def test_12_essential_briefing_missing_blocks_whole_demo(self):
        v=clinician()
        v["resumo_whatsapp"]=None
        v["status"]="aguardando_informacoes"
        v["coleta_pendente"]=["Exames fictícios: quais?"]
        v["painel"]["resumo"]["exames"]=None
        out=self.check(view=v)
        self.assertFalse(out["fictional_integrated_review_ready"])
        self.assertIsNone(out["mock_poll"])
        self.assertIn("briefing_requires_essential_patient_answers",out["blockers"])

    def test_13_history_inside_summary_blocks_whole_demo(self):
        v=clinician()
        v["painel"]["resumo"]["historico"]={"confidencial":"não vazar"}
        out=self.check(view=v)
        self.assertIn("briefing_privacy_separation_invalid",out["blockers"])
        self.assertIsNone(out["mock_poll"])

    def test_14_report_never_includes_briefing_text_or_contact(self):
        out=self.check()
        rendered=repr(out)
        for secret in ("Avaliação sintética","Ultrassom de teste",
                       "nota médica secreta","nao_publicar_contato",
                       "leadA","convenio ficticio"):
            self.assertNotIn(secret,rendered)

    def test_15_employee_without_sales_role_cannot_access_integrated_result(self):
        with self.assertRaises(PermissionError):
            self.check(operator=replace(self.operator,role="reception"))

    def test_16_other_clinic_operator_denied_before_any_assessment(self):
        with self.assertRaises(PermissionError):
            self.check(operator=replace(self.operator,clinic_id="clinicB"))

    def test_17_paused_operator_cannot_resume_workflow(self):
        with self.assertRaises(PermissionError):
            self.check(operator=replace(self.operator,emergency_paused=True))

    def test_18_expired_attested_session_denied(self):
        with self.assertRaises(PermissionError):
            self.check(operator=replace(self.operator,session_fresh_upstream=False))

    def test_19_google_source_is_not_accepted_as_fictional_proof(self):
        source=replace(self.params["source"],provider="google")
        with self.assertRaises(PermissionError):
            self.check(config=self.with_field("source",source))

    def test_20_stale_view_rejected(self):
        with self.assertRaises(ValueError):
            self.check(config=self.with_field("now",NOW+timedelta(minutes=6)),
                       month="2026-10")

    def test_21_cross_clinic_calendar_rejected(self):
        view=replace(self.params["view"],clinic_id="clinicB")
        with self.assertRaises(PermissionError):
            self.check(config=self.with_field("view",view))

    def test_22_no_real_world_side_effects_even_on_ready(self):
        out=self.check()
        for name in ("messages_sent","patients_billed",
                     "google_events_written","business_contacts_sent",
                     "contracts_created","invoices_issued"):
            self.assertEqual(out[name],0)
        self.assertFalse(out["booking_performed"])
        self.assertFalse(out["real_pilot_authorized"])
        self.assertTrue(out["requires_provider_refresh_before_booking"])

    def test_23_orchestration_does_not_reserve_spend_or_change_database(self):
        before=self.ledger.month_summary(clinic_id="clinicA",month="2026-10")
        for mode in ("day","time","any"):
            self.check(priority=mode)
        after=self.ledger.month_summary(clinic_id="clinicA",month="2026-10")
        self.assertEqual(before,after)

    def test_24_wrong_cost_month_denied(self):
        with self.assertRaises(ValueError):
            self.check(month="2026-11")

    def test_25_malformed_or_extra_preflight_keys_denied(self):
        with self.assertRaises(ValueError):
            self.check(config={**self.params,"hidden_private_payload":"data"})
        with self.assertRaises(ValueError):
            self.check(config={k:v for k,v in self.params.items() if k!="lead"})

    def test_26_budget_not_configured_denies_fictional_poll(self):
        other=MessageCostLedger(Path(self.ledger.path).parent/"no-budget.sqlite")
        out=self.check(internal_cost_ledger=other)
        self.assertFalse(out["fictional_integrated_review_ready"])
        self.assertIn("budget_not_ready",out["blockers"])

    def test_27_unknown_patient_consent_type_denied(self):
        with self.assertRaises(ValueError):
            self.check(patient_contact_authorized=1)

    def test_28_priority_invalid_rejected(self):
        with self.assertRaises(ValueError):
            self.check(priority="foo")

    def test_29_no_slots_blocks_both_five_and_patient_gates(self):
        newview=CalendarView("clinicA",NOW,())
        out=self.check(config=self.with_field("view",newview))
        self.assertFalse(out["fictional_integrated_review_ready"])
        self.assertIn("no_mock_slots",out["blockers"])
        self.assertIsNone(out["mock_poll"])

    def test_31_clinic_bound_b2b_token_allows_only_its_tenant(self):
        out=self.check()
        self.assertTrue(out["b2b_lead_bound_to_same_mock_clinic"])
        self.assertTrue(out["b2b_lead_binding_is_not_real_consent"])
        self.assertFalse(out["real_pilot_authorized"])

    def test_32_lead_token_signed_for_other_clinic_denied(self):
        cross=seal_mock_lead_scope(clinic_id="clinicB",lead_id="leadA",
                                  now=NOW,secret=MOCK_B2B_KEY)
        with self.assertRaises(PermissionError):
            self.check(mock_lead_scope_token=cross)

    def test_33_lead_token_signed_for_other_lead_denied(self):
        wrong=seal_mock_lead_scope(clinic_id="clinicA",lead_id="leadB",
                                  now=NOW,secret=MOCK_B2B_KEY)
        with self.assertRaises(PermissionError):
            self.check(mock_lead_scope_token=wrong)

    def test_34_signature_tampering_denied(self):
        valid=seal_mock_lead_scope(clinic_id="clinicA",lead_id="leadA",
                                  now=NOW,secret=MOCK_B2B_KEY)
        bad=valid[:-1]+("1" if valid[-1]!="1" else "0")
        with self.assertRaises(PermissionError):
            self.check(mock_lead_scope_token=bad)

    def test_35_wrong_key_denied(self):
        with self.assertRaises(PermissionError):
            self.check(mock_lead_scope_secret=b"other-fictional-32-byte-secret-"+b"x"*32)

    def test_36_expired_lead_token_denied_without_expired_session(self):
        expired=seal_mock_lead_scope(clinic_id="clinicA",lead_id="leadA",
                                    now=NOW-timedelta(minutes=10),
                                    lifetime_seconds=120,secret=MOCK_B2B_KEY)
        with self.assertRaises(ValueError):
            self.check(mock_lead_scope_token=expired)

    def test_37_recent_signature_cannot_be_used_before_issuance(self):
        future=seal_mock_lead_scope(clinic_id="clinicA",lead_id="leadA",
                                   now=NOW+timedelta(minutes=1),
                                   secret=MOCK_B2B_KEY)
        with self.assertRaises(ValueError):
            self.check(mock_lead_scope_token=future)

    def test_38_unauthorized_lead_remains_blocked_despite_valid_binding(self):
        lead=replace(self.params["lead"],business_contact_permission=False)
        out=self.check(config=self.with_field("lead",lead))
        self.assertIn("business_contact_not_permitted",out["blockers"])
        self.assertFalse(out["fictional_integrated_review_ready"])

    def test_39_bound_lead_does_not_override_patient_contact_optout(self):
        out=self.check(patient_contact_authorized=False)
        self.assertIn("patient_contact_not_permitted",out["blockers"])
        self.assertIsNone(out["mock_poll"])

    def recovered_vacancy(self):
        """Construct a real OFFLINE booking/cancel saga bound to our fake clinic."""
        from nexus_adaptacao.booking_bridge import BookingBridge
        from nexus_adaptacao.cancel_bridge import CancelBridge
        from nexus_adaptacao.calendar_saga import CalendarSaga
        from nexus_adaptacao.durable_agenda import DurableAgenda
        from nexus_adaptacao.mock_calendar_writer import SQLiteMockCalendar
        from test_confirmed_vacancy_preflight import mock_agenda, START
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base=Path(tmp.name)
        path=base/"agenda.sqlite"
        external=SQLiteMockCalendar(base/"mock-google.sqlite")
        saga=CalendarSaga(base/"mock-saga.sqlite",external)
        agenda=DurableAgenda.create(path,"clinicA",mock_agenda())
        booking=BookingBridge(path,"clinicA",saga)
        cancel=CancelBridge(path,"clinicA",saga)
        first=agenda.create_offer("p0",now=NOW)
        active=booking.submit(first.offer_id,"slotA","original",now=NOW)
        self.assertEqual(active.status,"confirmed")
        current=CalendarView("clinicA",NOW,(
            CalendarSlot("slotA","dr",START,START+timedelta(hours=1)),
            CalendarSlot("slotB","dr",START+timedelta(hours=1),
                         START+timedelta(hours=2)),
        ))
        config=dict(self.params,view=current)
        return cancel,active.booking_id,config,agenda

    def recovery_check(self, cancel, config):
        return self.check(config=config,request_kind="cancelled_slot",
                          verified_cancel_bridge=cancel,
                          cancellation_request_id="cancel-1",priority="any")

    def test_41_pending_cancellation_cannot_create_recovery_menu(self):
        cancel,booking_id,config,agenda=self.recovered_vacancy()
        self.assertEqual(cancel.stage(booking_id,"cancel-1",now=NOW).status,
                         "pending_external")
        result=self.recovery_check(cancel,config)
        self.assertFalse(result["fictional_integrated_review_ready"])
        self.assertIsNone(result["mock_poll"])
        self.assertIn("cancellation_not_committed",result["blockers"])
        self.assertEqual(agenda.active_count(),1)
        self.assertEqual(result["messages_sent"],0)

    def test_42_confirmed_cancel_offers_only_one_recovered_slot(self):
        cancel,booking_id,config,agenda=self.recovered_vacancy()
        self.assertEqual(cancel.submit(booking_id,"cancel-1",now=NOW).status,
                         "confirmed")
        result=self.recovery_check(cancel,config)
        self.assertTrue(result["fictional_integrated_review_ready"])
        self.assertEqual(result["mock_poll"]["slot_ids"],["slotA"])
        self.assertNotIn("slotB",repr(result["mock_poll"]))
        self.assertFalse(result["booking_performed"])
        self.assertEqual(result["google_events_written"],0)

    def test_43_mid_cancellation_crash_does_not_unlock_before_commit(self):
        from nexus_adaptacao.calendar_saga import SimulatedInterruption
        cancel,booking_id,config,agenda=self.recovered_vacancy()
        cancel.stage(booking_id,"cancel-1",now=NOW)
        with self.assertRaises(SimulatedInterruption):
            cancel.process("cancel-1",interrupt_at="after_external")
        result=self.recovery_check(cancel,config)
        self.assertFalse(result["fictional_integrated_review_ready"])
        self.assertIsNone(result["mock_poll"])
        self.assertIn("cancellation_not_committed",result["blockers"])
        self.assertEqual(agenda.active_count(),1)

    def test_44_safe_recovery_after_crash_releases_exact_one_slot(self):
        from nexus_adaptacao.calendar_saga import SimulatedInterruption
        cancel,booking_id,config,agenda=self.recovered_vacancy()
        cancel.stage(booking_id,"cancel-1",now=NOW)
        with self.assertRaises(SimulatedInterruption):
            cancel.process("cancel-1",interrupt_at="after_external")
        self.assertEqual(cancel.recover()[0].status,"confirmed")
        result=self.recovery_check(cancel,config)
        self.assertTrue(result["fictional_integrated_review_ready"])
        self.assertEqual(result["mock_poll"]["slot_ids"],["slotA"])
        self.assertEqual(agenda.active_count(),0)
        self.assertEqual(result["patients_billed"],0)

    def test_45_recovered_slot_denied_if_cost_uncertain(self):
        cancel,booking_id,config,agenda=self.recovered_vacancy()
        cancel.submit(booking_id,"cancel-1",now=NOW)
        self.ledger.hold_uncertain(clinic_id="clinicA",
                                   intent_id="op-"+"1"*32)
        result=self.recovery_check(cancel,config)
        self.assertFalse(result["fictional_integrated_review_ready"])
        self.assertIn("budget_not_ready",result["blockers"])
        self.assertIsNone(result["mock_poll"])

    def test_40_lead_binding_does_not_change_cost_database(self):
        before=self.ledger.month_summary(clinic_id="clinicA",month="2026-10")
        self.check()
        after=self.ledger.month_summary(clinic_id="clinicA",month="2026-10")
        self.assertEqual(before,after)

    def test_30_repeated_same_view_is_decision_only(self):
        self.assertEqual(self.check(),self.check())
        self.assertFalse(self.check()["real_pilot_authorized"])


    def test_46_untyped_lead_dictionary_rejected_before_scope_check(self):
        fake={"lead_id":"leadA","stage":"pilot_proposed",
              "business_contact_permission":True}
        with self.assertRaises(ValueError):
            self.check(config=self.with_field("lead",fake))

    def test_47_none_lead_rejected_before_scope_check(self):
        with self.assertRaises(ValueError):
            self.check(config=self.with_field("lead",None))

    def test_48_forged_lazy_lead_property_not_evaluated(self):
        class HostileLead:
            @property
            def lead_id(self):
                raise AssertionError("Untrusted property should never be accessed")
        with self.assertRaises(ValueError):
            self.check(config=self.with_field("lead",HostileLead()))

    def test_49_revoked_b2b_permission_blocks_even_with_valid_scope(self):
        withdrawn=replace(self.params["lead"],
                          business_contact_permission=False)
        result=self.check(config=self.with_field("lead",withdrawn))
        self.assertFalse(result["fictional_integrated_review_ready"])
        self.assertIsNone(result["mock_poll"])
        self.assertIn("business_contact_not_permitted",result["blockers"])
        self.assertEqual(result["business_contacts_sent"],0)

    def test_50_missing_diagnosis_prevents_commercial_demo(self):
        withdrawn=replace(self.params["lead"],diagnosed_problem=False)
        result=self.check(config=self.with_field("lead",withdrawn))
        self.assertFalse(result["fictional_integrated_review_ready"])
        self.assertEqual(result["contracts_created"],0)
        self.assertIsNone(result["mock_poll"])

    def test_51_missing_pilot_readiness_prevents_commercial_demo(self):
        withdrawn=replace(self.params["lead"],readiness_for_pilot=False)
        result=self.check(config=self.with_field("lead",withdrawn))
        self.assertFalse(result["fictional_integrated_review_ready"])
        self.assertEqual(result["patients_billed"],0)
        self.assertIsNone(result["mock_poll"])

    def test_52_cross_front_failures_cannot_reserve_internal_spend(self):
        before=self.ledger.month_summary(clinic_id="clinicA",month="2026-10")
        variants=(
            self.with_field("lead",replace(self.params["lead"],
                                            business_contact_permission=False)),
            self.with_field("lead",replace(self.params["lead"],
                                            diagnosed_problem=False)),
        )
        for config in variants:
            result=self.check(config=config)
            self.assertFalse(result["fictional_integrated_review_ready"])
        self.assertEqual(before,self.ledger.month_summary(
            clinic_id="clinicA",month="2026-10"))

    def test_53_full_six_front_result_contains_no_customer_charge(self):
        out=self.check()
        self.assertTrue(out["one_subscription_per_clinic"])
        self.assertEqual(out["billable_unit"],
                         "unique_patients_served_not_messages_or_professionals")
        self.assertEqual(out["patients_billed"],0)
        self.assertEqual(out["invoices_issued"],0)
        self.assertEqual(out["messages_sent"],0)
        self.assertTrue(out["requires_separate_booking_confirmation"])


if __name__ == "__main__":
    unittest.main()
