"""SQLite deduplication and economic reconciliation tests for fictional NEXUS.

No messages are sent, no calendar is changed, and no invoice is created.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
import sqlite3
import tempfile
import unittest
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from nexus_adaptacao.channel_presentation import MenuChoice, plan_interactive_menu
from nexus_adaptacao.demo_menu_reply_ledger import DemoMenuReplyLedger
from nexus_adaptacao.interactive_menu_context import seal_menu_context, validate_menu_context
from nexus_adaptacao.billing import ClinicPlan
from nexus_adaptacao.clinic_economics import plan_operating_budget
from nexus_adaptacao.five_fronts_preflight import assess_five_fronts_pilot_preflight
from nexus_adaptacao.aggregate_metrics import PeriodTotals
from nexus_adaptacao.availability_contract import CalendarSlot, CalendarView
from nexus_adaptacao.calendar_source_gate import CalendarSource
from nexus_adaptacao.lead_pipeline import B2BLead
from nexus_adaptacao.lead_qualification import ClinicProfile

NOW = datetime(2026,10,21,13,0,tzinfo=timezone.utc)
SIGNING_KEY = b"fake-signing-key-for-offline-only-123456789"
DIGEST_KEY = b"separate-hmac-ledger-key-for-local-tests-00"
CLINIC = "fictional_clinic_a"
CONTACT = "not-a-real-patient-001"

def menu():
    return plan_interactive_menu("Qual horário prefere?", (
        MenuChoice("time:09:00","09:00"), MenuChoice("time:10:00","10:00"),
        MenuChoice("time:11:00","11:00")))

def multi_menu():
    return plan_interactive_menu("Escolha um horário da página",tuple(
        MenuChoice(f"pick:{i}",f"Horário {i}") for i in range(15)),page=0)

def token(menu_obj=None, *, clinic=CLINIC, contact=CONTACT):
    m=menu_obj if menu_obj is not None else menu()
    return seal_menu_context(m,clinic_id=clinic,contact_reference=contact,
                             issued_at=NOW,secret=SIGNING_KEY)

def receive(ledger, signed, *, menu_obj=None, reply="time:09:00",
            clinic=CLINIC, contact=CONTACT, now=None):
    return ledger.receive_demo_reply(token=signed,
        menu=menu_obj if menu_obj is not None else menu(),reply_id=reply,
        clinic_id=clinic,contact_reference=contact,
        now=now or NOW+timedelta(seconds=2),signing_secret=SIGNING_KEY)


class DurableReplyTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.path=Path(self.temp.name)/"replies.sqlite3"
        self.ledger=DemoMenuReplyLedger(self.path,digest_key=DIGEST_KEY)
    def tearDown(self):
        self.temp.cleanup()

    def test_first_reply_stored_without_booking(self):
        result=receive(self.ledger,token())
        self.assertTrue(result["first_reply_registered"])
        self.assertFalse(result["identical_replay_detected"])
        self.assertEqual(result["appointments_booked"],0)
        self.assertEqual(result["billable_patients"],0)
        self.assertEqual(result["provider_messages_sent"],0)
        self.assertTrue(result["requires_second_click"])

    def test_duplicate_same_reply_is_idempotent(self):
        signed=token()
        first=receive(self.ledger,signed)
        second=receive(self.ledger,signed)
        self.assertTrue(first["first_reply_registered"])
        self.assertFalse(second["first_reply_registered"])
        self.assertTrue(second["identical_replay_detected"])
        self.assertEqual(self.ledger.count(clinic_id=CLINIC),1)

    def test_second_distinct_reply_refused(self):
        signed=token()
        receive(self.ledger,signed)
        with self.assertRaises(PermissionError):
            receive(self.ledger,signed,reply="time:10:00")
        self.assertEqual(self.ledger.count(clinic_id=CLINIC),1)

    def test_duplicate_survives_process_restart(self):
        signed=token()
        receive(self.ledger,signed)
        new=DemoMenuReplyLedger(self.path,digest_key=DIGEST_KEY)
        self.assertTrue(receive(new,signed)["identical_replay_detected"])

    def test_conflicting_reply_survives_restart(self):
        signed=token()
        receive(self.ledger,signed)
        restarted=DemoMenuReplyLedger(self.path,digest_key=DIGEST_KEY)
        with self.assertRaises(PermissionError):
            receive(restarted,signed,reply="time:11:00")

    def test_distinct_menus_at_same_timestamp_have_distinct_tokens(self):
        first=token()
        second=token()
        self.assertNotEqual(first,second)
        receive(self.ledger,first)
        receive(self.ledger,second)
        self.assertEqual(self.ledger.count(clinic_id=CLINIC),2)

    def test_same_menu_new_clinic_is_isolated(self):
        first=token()
        second=token(clinic="fictional_clinic_b")
        receive(self.ledger,first)
        receive(self.ledger,second,clinic="fictional_clinic_b")
        self.assertEqual(self.ledger.count(clinic_id=CLINIC),1)
        self.assertEqual(self.ledger.count(clinic_id="fictional_clinic_b"),1)

    def test_replay_into_another_clinic_refused(self):
        with self.assertRaises(PermissionError):
            receive(self.ledger,token(),clinic="fictional_clinic_b")
        self.assertEqual(self.ledger.count(clinic_id=CLINIC),0)

    def test_replay_into_another_contact_refused(self):
        with self.assertRaises(PermissionError):
            receive(self.ledger,token(),contact="another_contact")
        self.assertEqual(self.ledger.count(clinic_id=CLINIC),0)

    def test_wrong_signing_key_refused_without_db_write(self):
        signed=token()
        with self.assertRaises(PermissionError):
            self.ledger.receive_demo_reply(token=signed,menu=menu(),
                reply_id="time:09:00",clinic_id=CLINIC,
                contact_reference=CONTACT,now=NOW+timedelta(seconds=1),
                signing_secret=b"another-distinct-long-signing-secret-000")
        self.assertEqual(self.ledger.count(clinic_id=CLINIC),0)

    def test_expired_menu_refused_without_db_write(self):
        with self.assertRaises(ValueError):
            receive(self.ledger,token(),now=NOW+timedelta(minutes=6))
        self.assertEqual(self.ledger.count(clinic_id=CLINIC),0)

    def test_offpage_reply_refused_without_db_write(self):
        m=multi_menu()
        signed=token(m)
        with self.assertRaises(ValueError):
            receive(self.ledger,signed,menu_obj=m,reply="pick:14")
        self.assertEqual(self.ledger.count(clinic_id=CLINIC),0)

    def test_navigation_is_not_booking(self):
        m=multi_menu()
        r=receive(self.ledger,token(m),menu_obj=m,reply=m["navigation_ids"]["next"])
        self.assertEqual(r["action"],"refresh_menu")
        self.assertFalse(r["requires_second_click"])
        self.assertEqual(r["appointments_booked"],0)

    def test_raw_token_and_contact_not_stored(self):
        signed=token()
        receive(self.ledger,signed)
        contents=self.path.read_bytes()
        self.assertNotIn(signed.encode(),contents)
        self.assertNotIn(CONTACT.encode(),contents)
        self.assertNotIn(b"time:09:00",contents)

    def test_concurrent_identical_replies_only_one_insert(self):
        signed=token()
        with ThreadPoolExecutor(max_workers=6) as pool:
            responses=list(pool.map(lambda _:receive(self.ledger,signed),range(8)))
        self.assertEqual(sum(x["first_reply_registered"] for x in responses),1)
        self.assertEqual(sum(x["identical_replay_detected"] for x in responses),7)

    def test_concurrent_competing_replies_accepts_only_one(self):
        signed=token()
        def submit(i):
            try:
                return receive(self.ledger,signed,reply="time:09:00" if i % 2 else "time:10:00")
            except PermissionError:
                return None
        with ThreadPoolExecutor(max_workers=4) as pool:
            answers=list(pool.map(submit,range(8)))
        self.assertTrue(any(x is None for x in answers))
        self.assertEqual(sum(x is not None and x["first_reply_registered"] for x in answers),1)
        self.assertEqual(self.ledger.count(clinic_id=CLINIC),1)

    def test_invalid_digest_key_denied(self):
        with self.assertRaises(ValueError):
            DemoMenuReplyLedger(self.path,digest_key=b"short")

    def test_wrong_reply_id_no_persistence(self):
        with self.assertRaises(ValueError):
            receive(self.ledger,token(),reply="not-offered")
        self.assertEqual(self.ledger.count(clinic_id=CLINIC),0)

    def test_local_database_contains_no_clinical_briefing(self):
        receive(self.ledger,token())
        data=self.path.read_bytes()
        for clinical_word in (b"motivo_consulta",b"quais_exames",b"diagnostico"):
            self.assertNotIn(clinical_word,data)


PLANS={
    "essencial":ClinicPlan("essencial",Decimal("697.00"),300,Decimal("2.50")),
    "avancado":ClinicPlan("avancado",Decimal("1197.00"),800,Decimal("1.80")),
}
COSTS=dict(provider_per_message_brl=".01",ai_per_patient_brl=".05",
           infra_brl="10",support_brl="25",tax_rate=".1",
           monthly_variable_cost_cap_brl="100")


def pilot(**changes):
    budget=plan_operating_budget(plan=PLANS["essencial"],expected_patients=150,
                                 expected_messages_per_patient="5",**COSTS)
    args=dict(clinic_id=CLINIC,
        view=CalendarView(CLINIC,NOW,(CalendarSlot(
            "s1","p1",NOW+timedelta(hours=2),NOW+timedelta(hours=3)),)),
        source=CalendarSource(CLINIC,"cal1","offline_mock","rev1",True,NOW,False),
        allowed_calendar_ids=("cal1",),
        profile=ClinicProfile("fisioterapia",250,3,True,True,True,True),
        lead=B2BLead("lead1",stage="diagnosis_completed",
                    business_contact_permission=True,diagnosed_problem=True,
                    readiness_for_pilot=True),
        agenda_totals=PeriodTotals(100,60,10,5,20,10,6,4,2),
        budget=budget,plans=PLANS,cost_assumptions=dict(COSTS),
        average_messages_per_patient="5",stressed_messages_per_patient="40",now=NOW)
    args.update(changes)
    return assess_five_fronts_pilot_preflight(**args)


class ReconcilingEconomicsTests(unittest.TestCase):
    def test_matching_price_and_costs_allows_only_fake_demo(self):
        r=pilot()
        self.assertTrue(r["fictional_demo_may_be_presented_for_human_review"])
        self.assertTrue(r["cost_screen"]["budget_reconciles_with_scenario"])
        self.assertFalse(r["real_pilot_authorized"])

    def test_budget_from_wrong_price_revision_is_blocked(self):
        alternate=ClinicPlan("essencial",Decimal("99.00"),300,Decimal("2.50"))
        budget=plan_operating_budget(plan=alternate,
            expected_patients=150,expected_messages_per_patient="5",**COSTS)
        r=pilot(budget=budget)
        self.assertIn("financial_assumptions_mismatch",r["mock_demo_blockers"])
        self.assertFalse(r["fictional_demo_may_be_presented_for_human_review"])

    def test_message_volume_disagreement_blocks_fake_demo(self):
        r=pilot(average_messages_per_patient="6")
        self.assertIn("financial_assumptions_mismatch",r["mock_demo_blockers"])

    def test_hidden_provider_cost_difference_detected(self):
        costs=dict(COSTS,provider_per_message_brl=".1")
        r=pilot(cost_assumptions=costs)
        self.assertIn("financial_assumptions_mismatch",r["mock_demo_blockers"])

    def test_tax_assumption_disagreement_is_detected(self):
        costs=dict(COSTS,tax_rate=".20")
        r=pilot(cost_assumptions=costs)
        self.assertIn("financial_assumptions_mismatch",r["mock_demo_blockers"])

    def test_budget_risk_marker_disagreement_fails_closed(self):
        original=plan_operating_budget(plan=PLANS["essencial"],
            expected_patients=150,expected_messages_per_patient="5",**COSTS)
        original["estimated_contribution_brl"]="1.00"
        r=pilot(budget=original)
        self.assertIn("financial_assumptions_mismatch",r["mock_demo_blockers"])

    def test_completed_pilot_does_not_receive_repeat_demo_offer(self):
        lead=B2BLead("old_lead",stage="pilot_completed",
            business_contact_permission=True,diagnosed_problem=True,
            readiness_for_pilot=True)
        r=pilot(lead=lead)
        self.assertIn("crm_stage_not_ready",r["mock_demo_blockers"])
        self.assertFalse(r["fictional_demo_may_be_presented_for_human_review"])

    def test_provider_pricing_spike_requires_financial_review(self):
        costs=dict(COSTS,provider_per_message_brl="4")
        r=pilot(cost_assumptions=costs)
        self.assertIn("financial_review_required",r["mock_demo_blockers"])
        self.assertFalse(r["real_pilot_authorized"])

    def test_pilot_disqualified_never_offered(self):
        lead=B2BLead("disqualified",stage="disqualified",
            business_contact_permission=True,diagnosed_problem=True,
            readiness_for_pilot=True)
        r=pilot(lead=lead)
        self.assertFalse(r["fictional_demo_may_be_presented_for_human_review"])
        self.assertFalse(r["proposal_to_contact_sent"])


if __name__=="__main__":
    unittest.main()
