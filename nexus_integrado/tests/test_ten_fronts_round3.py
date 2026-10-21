"""Third NEXUS development round: offline security, slots, costs, and isolation."""
from __future__ import annotations
import hashlib
import hmac
import json
import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from decimal import Decimal
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from nexus_adaptacao.availability_contract import (CalendarSlot, CalendarView, preference_prompt,
    preference_options, slots_for_choice, seal_slot_selection, revalidate_slot_selection)
from nexus_adaptacao.provider_receipts import ProviderReceiptLedger
from nexus_adaptacao.clinic_economics import plan_operating_budget
from nexus_adaptacao.billing import ClinicPlan

NOW = datetime(2026, 10, 21, 13, 0, tzinfo=timezone.utc)
KEY = b'reliable-key-for-offline-nexus-local-only-0000'
APP = b'mock-app-secret-32-or-more-bytes-for-tests'
PLAN = ClinicPlan('demonstracao', Decimal('500.00'), 200, Decimal('2.00'))


def slot(name='slot1', professional='prof1', hour=14, length=60):
    start = NOW.replace(hour=hour)
    return CalendarSlot(name, professional, start, start + timedelta(minutes=length))


def view(clinic='clinica1', slots=None, at=NOW):
    return CalendarView(clinic, at, tuple(slots if slots is not None else [slot()]))


class AvailabilityRound3(unittest.TestCase):
    def test_greeting_asks_preference_after_calendar_read(self):
        result = preference_prompt(view(), now=NOW)
        self.assertEqual(result['kind'], 'button')
        self.assertEqual(len(result['buttons']), 3)
        self.assertTrue(result['must_refresh_before_confirmation'])
    def test_zero_slots_falls_back_to_team(self):
        self.assertEqual(preference_prompt(view(slots=[]), now=NOW)['kind'], 'no_availability')
    def test_priority_day_returns_actual_calendar_days(self):
        v = view(slots=[slot('one', 'p1', 14), slot('two', 'p2', 15)])
        result = preference_options(v, now=NOW, mode='day')
        self.assertEqual(len(result['buttons']), 1)
        self.assertEqual(result['buttons'][0]['id'], 'day:2026-10-21')
    def test_priority_time_returns_actual_clock_times(self):
        result = preference_options(view(slots=[slot('one','p1',14),slot('two','p2',15)]), now=NOW, mode='time')
        self.assertEqual([x['id'] for x in result['buttons']], ['time:11:00','time:12:00'])
    def test_day_offers_only_that_day(self):
        result = slots_for_choice(view(), now=NOW, mode='day', chosen='day:2026-10-21')
        self.assertEqual(result['slot_ids'], ['slot1'])
        self.assertTrue(result['requires_separate_confirmation'])
        self.assertFalse(result['booking_performed'])
    def test_time_offers_only_matching_time(self):
        v = view(slots=[slot('one','p1',14),slot('two','p2',15)])
        result=slots_for_choice(v, now=NOW, mode='time', chosen='time:12:00')
        self.assertEqual(result['slot_ids'], ['two'])
    def test_any_offers_all(self):
        self.assertEqual(slots_for_choice(view(),now=NOW,mode='any',chosen='priority.any')['slot_ids'],['slot1'])
    def test_forged_day_not_offered(self):
        self.assertTrue(slots_for_choice(view(),now=NOW,mode='day',chosen='day:2030-12-01')['must_refresh'])
    def test_invalid_time_refused(self):
        with self.assertRaises(ValueError): slots_for_choice(view(),now=NOW,mode='time',chosen='time:99:99')
    def test_stale_snapshot_refused(self):
        with self.assertRaises(ValueError): preference_prompt(view(at=NOW-timedelta(minutes=6)),now=NOW)
    def test_future_snapshot_refused(self):
        with self.assertRaises(ValueError): preference_prompt(view(at=NOW+timedelta(minutes=1)),now=NOW)
    def test_no_past_slots(self):
        past=CalendarSlot('past','p1',NOW-timedelta(hours=2),NOW-timedelta(hours=1))
        self.assertEqual(preference_prompt(view(slots=[past]),now=NOW)['kind'],'no_availability')
    def test_duplicates_rejected(self):
        with self.assertRaises(ValueError):view(slots=[slot(),slot()])
    def test_same_professional_overlap_rejected(self):
        with self.assertRaises(ValueError):view(slots=[slot('one','p1',14),slot('two','p1',14)])
    def test_other_professional_same_time_allowed(self):
        self.assertEqual(len(view(slots=[slot('a','p1',14),slot('b','p2',14)]).slots),2)
    def test_naive_timestamp_rejected(self):
        with self.assertRaises(ValueError):CalendarSlot('a','p1',datetime(2026,10,21,14),datetime(2026,10,21,15))
    def test_boolean_max_age_not_accepted(self):
        from nexus_adaptacao.availability_contract import _fresh_slots
        with self.assertRaises(ValueError):_fresh_slots(view(),now=NOW,max_age_seconds=True)
    def test_selection_token_verified_not_booked(self):
        token=seal_slot_selection(view(),slot_id='slot1',patient_reference='client42',now=NOW,secret=KEY)
        fresh=view(at=NOW+timedelta(minutes=1))
        result=revalidate_slot_selection(token,fresh,patient_reference='client42',now=NOW+timedelta(minutes=1),secret=KEY)
        self.assertTrue(result['first_click_valid'])
        self.assertFalse(result['booking_confirmed'])
    def test_other_patient_rejected(self):
        tok=seal_slot_selection(view(),slot_id='slot1',patient_reference='pat1',now=NOW,secret=KEY)
        with self.assertRaises(PermissionError):revalidate_slot_selection(tok,view(),patient_reference='pat2',now=NOW,secret=KEY)
    def test_other_clinic_rejected(self):
        tok=seal_slot_selection(view(),slot_id='slot1',patient_reference='pat1',now=NOW,secret=KEY)
        with self.assertRaises(PermissionError):revalidate_slot_selection(tok,view('clinica2'),patient_reference='pat1',now=NOW,secret=KEY)
    def test_tampered_signature_rejected(self):
        tok=seal_slot_selection(view(),slot_id='slot1',patient_reference='pat1',now=NOW,secret=KEY)
        with self.assertRaises(PermissionError):revalidate_slot_selection(tok[:-1]+('0' if tok[-1]!='0' else '1'),view(),patient_reference='pat1',now=NOW,secret=KEY)
    def test_different_slot_duration_rejected(self):
        tok=seal_slot_selection(view(),slot_id='slot1',patient_reference='pat1',now=NOW,secret=KEY)
        updated=view(slots=[slot(length=90)])
        with self.assertRaises(ValueError):revalidate_slot_selection(tok,updated,patient_reference='pat1',now=NOW,secret=KEY)
    def test_expired_token_rejected(self):
        tok=seal_slot_selection(view(),slot_id='slot1',patient_reference='pat1',now=NOW,secret=KEY,lifetime_seconds=60)
        with self.assertRaises(ValueError):revalidate_slot_selection(tok,view(at=NOW+timedelta(seconds=61)),patient_reference='pat1',now=NOW+timedelta(seconds=61),secret=KEY)
    def test_missing_slot_no_reuse(self):
        tok=seal_slot_selection(view(),slot_id='slot1',patient_reference='pat1',now=NOW,secret=KEY)
        with self.assertRaises(ValueError):revalidate_slot_selection(tok,view(slots=[]),patient_reference='pat1',now=NOW,secret=KEY)
    def test_secret_too_short_rejected(self):
        with self.assertRaises(ValueError):seal_slot_selection(view(),slot_id='slot1',patient_reference='pat1',now=NOW,secret=b'bad')


def webhook(mid='wamid.abc123',status='sent',ts='1792587600',phone='10101', rows=None, messages=None):
    value={'messaging_product':'whatsapp','metadata':{'phone_number_id':phone},
           'statuses':rows if rows is not None else [{'id':mid,'status':status,'timestamp':ts}]}
    if messages is not None: value['messages']=messages
    return json.dumps({'object':'whatsapp_business_account','entry':[{'changes':[{'field':'messages','value':value}]}]},separators=(',',':')).encode()


def sig(raw): return 'sha256='+hmac.new(APP,raw,hashlib.sha256).hexdigest()


class ReceiptsRound3(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.db=Path(self.tmp.name)/'receipt.sqlite3'
        self.ledger=ProviderReceiptLedger(self.db,digest_key=KEY)
    def tearDown(self):self.tmp.cleanup()
    def ingest(self,raw=None,**kw):
        data=raw if raw is not None else webhook(**kw)
        return self.ledger.ingest(raw=data,signature=sig(data),app_secret=APP,
                                  clinic_phone_ids={'clinica1':'10101','clinica2':'20202'})
    def test_signed_receipt_accepted(self):
        self.assertEqual(self.ingest()['accepted_receipts'],1)
    def test_duplicate_receipt_idempotent(self):
        self.ingest(); self.assertEqual(self.ingest()['duplicate_receipts'],1)
    def test_status_does_not_bill_any_patient(self):
        self.assertEqual(self.ingest(status='delivered')['patient_billable_count'],0)
    def test_state_monotonic(self):
        self.ingest(status='sent');self.ingest(status='read');self.ingest(status='delivered')
        self.assertEqual(self.ledger.state(clinic_id='clinica1',external_message_id='wamid.abc123'),'read')
    def test_distinct_clinics_isolated(self):
        self.ingest();self.ingest(raw=webhook(phone='20202',status='read'))
        self.assertEqual(self.ledger.state(clinic_id='clinica1',external_message_id='wamid.abc123'),'sent')
        self.assertEqual(self.ledger.state(clinic_id='clinica2',external_message_id='wamid.abc123'),'read')
    def test_invalid_signature_rejected(self):
        raw=webhook()
        with self.assertRaises(PermissionError):self.ledger.ingest(raw=raw,signature=sig(raw)[:-1]+('0' if sig(raw)[-1]!='0' else '1'),app_secret=APP,clinic_phone_ids={'clinica1':'10101'})
    def test_mixed_messages_rejected(self):
        with self.assertRaises(ValueError):self.ingest(raw=webhook(messages=[{'from':'1199999999','text':'PRIVATE'}]))
    def test_unknown_phone_rejected(self):
        with self.assertRaises(PermissionError):self.ingest(phone='30303')
    def test_bad_status_does_not_mutate(self):
        with self.assertRaises(ValueError):self.ingest(status='unknown')
        self.assertIsNone(self.ledger.state(clinic_id='clinica1',external_message_id='wamid.abc123'))
    def test_invalid_second_status_rolls_back_batch(self):
        rows=[{'id':'wamid.one','status':'sent','timestamp':'1792587600'},
              {'id':'wamid.two','status':'untrusted','timestamp':'1792587600'}]
        with self.assertRaises(ValueError):self.ingest(raw=webhook(rows=rows))
        self.assertIsNone(self.ledger.state(clinic_id='clinica1',external_message_id='wamid.one'))
    def test_conflicting_failure_flagged(self):
        self.ingest(status='read')
        self.assertEqual(self.ingest(status='failed')['conflicts_for_review'],1)
        self.assertEqual(self.ledger.state(clinic_id='clinica1',external_message_id='wamid.abc123'),'read')
    def test_failed_followed_by_delivered_conflicts(self):
        self.ingest(status='failed')
        self.assertEqual(self.ingest(status='delivered')['conflicts_for_review'],1)
    def test_conflicts_survive_reopen_for_human_review(self):
        self.ingest(status='read')
        result=self.ingest(status='failed')
        self.assertTrue(result['manual_review_required'])
        other=ProviderReceiptLedger(self.db,digest_key=KEY)
        self.assertEqual(other.unresolved_conflicts(clinic_id='clinica1'),1)
        self.assertEqual(other.unresolved_conflicts(clinic_id='clinica2'),0)
    def test_repeated_conflict_no_duplicate_incident(self):
        self.ingest(status='read');self.ingest(status='failed');self.ingest(status='failed')
        self.assertEqual(self.ledger.unresolved_conflicts(clinic_id='clinica1'),1)
    def test_same_batch_distinct_statuses_accepted(self):
        rows=[{'id':'wamid.one','status':'sent','timestamp':'1792587600'},
              {'id':'wamid.two','status':'delivered','timestamp':'1792587600'}]
        self.assertEqual(self.ingest(raw=webhook(rows=rows))['accepted_receipts'],2)
    def test_raw_ids_not_in_database(self):
        self.ingest(mid='wamid.SECRET-IDENTIFIER-12345')
        self.assertNotIn(b'SECRET-IDENTIFIER',self.db.read_bytes())
    def test_state_survives_reopen(self):
        self.ingest(status='delivered')
        other=ProviderReceiptLedger(self.db,digest_key=KEY)
        self.assertEqual(other.state(clinic_id='clinica1',external_message_id='wamid.abc123'),'delivered')
    def test_no_status_rejected(self):
        with self.assertRaises(ValueError):self.ingest(raw=webhook(rows=[]))
    def test_status_extra_fields_rejected(self):
        with self.assertRaises(ValueError):self.ingest(raw=webhook(rows=[{'id':'wamid.abc','status':'sent','timestamp':'1792587600','recipient_id':'PRIVATE'}]))
    def test_false_key_rejected(self):
        with self.assertRaises(ValueError):ProviderReceiptLedger(self.db,digest_key=b'123')


class EconomicsRound3(unittest.TestCase):
    def plan(self,**patch):
        d=dict(plan=PLAN,expected_patients=150,expected_messages_per_patient='5',provider_per_message_brl='0.01',
               ai_per_patient_brl='0.05',infra_brl='10',support_brl='25',tax_rate='.1',
               monthly_variable_cost_cap_brl='100',minimum_margin_pct='15')
        d.update(patch)
        return plan_operating_budget(**d)
    def test_per_clinic_only(self):
        self.assertTrue(self.plan()['doctors_not_priced_separately'])
    def test_no_invoice(self):
        self.assertTrue(self.plan()['does_not_invoice'])
    def test_baseline_positive(self):
        self.assertFalse(self.plan()['review_required'])
    def test_cost_ceiling_requires_review(self):
        self.assertIn('above_variable_cost_cap',self.plan(monthly_variable_cost_cap_brl='1')['warning_codes'])
    def test_expensive_ai_negative_margin(self):
        self.assertIn('negative_contribution',self.plan(ai_per_patient_brl='10')['warning_codes'])
    def test_too_high_minimum_margin(self):
        self.assertIn('below_minimum_margin',self.plan(minimum_margin_pct='95')['warning_codes'])
    def test_excess_patient_is_per_person_not_message(self):
        low=self.plan(expected_patients=205,expected_messages_per_patient='1')
        high=self.plan(expected_patients=205,expected_messages_per_patient='50')
        self.assertEqual(low['monthly_revenue_brl'],high['monthly_revenue_brl'])
    def test_invalid_margin(self):
        with self.assertRaises(ValueError):self.plan(minimum_margin_pct='NaN')
    def test_invalid_boolean_patient_count(self):
        with self.assertRaises(ValueError):self.plan(expected_patients=True)
    def test_manual_approval_always_needed(self):
        self.assertTrue(self.plan()['human_approval_required'])


if __name__=='__main__':unittest.main()

from nexus_adaptacao.aggregate_metrics import PeriodTotals
from nexus_adaptacao.privacy_dashboard import safe_dashboard_snapshot
from nexus_adaptacao.pilot_decision import decide_fictional_pilot
from nexus_adaptacao.lead_qualification import ClinicProfile
from nexus_adaptacao.lead_pipeline import B2BLead


def totals(slots=120, filled=90):
    return PeriodTotals(slots,filled,10,5,20,10,6,4,2)


def profile(optin=True,volume=240):
    return ClinicProfile('fisioterapia',volume,3,True,True,optin,True)


class DashboardRound3(unittest.TestCase):
    def test_normal_aggregate_has_metrics(self):
        self.assertEqual(safe_dashboard_snapshot(totals())['status'],'aggregate_only')
    def test_no_patient_identifiers(self):
        self.assertFalse(safe_dashboard_snapshot(totals())['contains_patient_data'])
    def test_suppress_small_cohort(self):
        self.assertIsNone(safe_dashboard_snapshot(totals(8,7))['metrics'])
    def test_suppress_low_utilization_small_numerator(self):
        self.assertIsNone(safe_dashboard_snapshot(totals(100,9))['metrics'])
    def test_inappropriate_threshold_fails(self):
        with self.assertRaises(ValueError):safe_dashboard_snapshot(totals(),minimum_cohort=True)
    def test_no_external_analytics(self):
        self.assertFalse(safe_dashboard_snapshot(totals())['sends_to_external_analytics'])
    def test_dashboard_does_not_count_advance_as_new(self):
        r=safe_dashboard_snapshot(totals())['metrics']
        self.assertEqual(r['incremental_booking_count'],6)
        self.assertEqual(r['advanced_appointments'],4)


class PilotRound3(unittest.TestCase):
    def decide(self,lead=None, optin=True, budget=None,volume=240):
        return decide_fictional_pilot(profile=profile(optin,volume),agenda=totals(),
             lead=lead or B2BLead('x1',business_contact_permission=True),
             budget=budget or plan_operating_budget(plan=PLAN,expected_patients=150,expected_messages_per_patient='5',
               provider_per_message_brl='0.01',ai_per_patient_brl='0.05',infra_brl='10',support_brl='25',
               tax_rate='.1',monthly_variable_cost_cap_brl='100'))
    def test_unconsented_does_not_contact(self):
        self.assertEqual(self.decide(optin=False)['suggested_next_action'],'aguardar_consentimento_empresarial')
    def test_unconsented_lead_does_not_contact(self):
        self.assertEqual(self.decide(lead=B2BLead('l2'))['suggested_next_action'],'aguardar_consentimento_empresarial')
    def test_undocumented_prospect_no_diagnosis(self):
        self.assertEqual(self.decide()['suggested_next_action'],'realizar_diagnostico_comercial')
    def test_bad_budget_blocked(self):
        with self.assertRaises(ValueError):self.decide(budget={'review_required': False})
    def test_high_costs_need_review(self):
        cost=plan_operating_budget(plan=PLAN,expected_patients=150,expected_messages_per_patient='5',
            provider_per_message_brl='0.01',ai_per_patient_brl='2',infra_brl='10',support_brl='25',
            tax_rate='.1',monthly_variable_cost_cap_brl='100')
        self.assertEqual(self.decide(budget=cost)['suggested_next_action'],'revisar_custos_antes_da_proposta')
    def test_ready_profile_still_only_demo(self):
        lead=B2BLead('c',business_contact_permission=True,diagnosed_problem=True,readiness_for_pilot=True)
        r=self.decide(lead=lead)
        self.assertEqual(r['suggested_next_action'],'oferecer_demo_ficticia_sem_dados_reais')
        self.assertFalse(r['pilot_activated'])
    def test_no_real_contact_is_performed(self):
        self.assertFalse(self.decide()['contact_sent'])
