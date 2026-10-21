"""Fourth ten-track round: provider provenance, tenant auth, month close, founders."""
from __future__ import annotations
import hashlib
import hmac
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from decimal import Decimal

from nexus_adaptacao.availability_contract import CalendarView, CalendarSlot, preference_prompt, slots_for_choice
from nexus_adaptacao.billing import BillingLedger, SIMULATION_PLANS
from nexus_adaptacao.provider_receipts import ProviderReceiptLedger
from nexus_adaptacao.aggregate_metrics import PeriodTotals
from nexus_adaptacao.calendar_source_gate import CalendarSource, prepare_readonly_offer
from nexus_adaptacao.clinic_access import ClinicOperator, guarded_dashboard
from nexus_adaptacao.billing_close import preview_month_close
from nexus_adaptacao.founder_offer import founder_simulation
from nexus_adaptacao.lead_pipeline import B2BLead
from nexus_adaptacao.briefing_contract import professional_briefing

NOW = datetime(2026, 10, 21, 12, tzinfo=timezone.utc)
KEY = b'only-offline-pretend-signature-key-material-xx'
APP = b'only-offline-fake-meta-signature-secret'

def calendar(clinic='clinic1', fetched_at=NOW, slots=None):
    if slots is None:
        slots = (CalendarSlot('slot1', 'doctor1', NOW + timedelta(hours=2), NOW + timedelta(hours=3)),)
    return CalendarView(clinic, fetched_at, tuple(slots))

def source(clinic='clinic1', **changes):
    kwargs = dict(clinic_id=clinic, calendar_id='cal1', provider='offline_mock', revision='rev1',
                  read_scope_attested=True, synced_at=NOW, revoked=False)
    kwargs.update(changes)
    return CalendarSource(**kwargs)

def totals(**overrides):
    data = dict(available_slots=100, filled_slots=60, cancelled_slots=15,
                recovered_cancelled_slots=8, offers_delivered=40, offers_accepted=25,
                net_new_bookings=12, advanced_appointments=9, interruptions_to_professional=3)
    data.update(overrides)
    return PeriodTotals(**data)

class CalendarSourceRound4(unittest.TestCase):
    def test_read_only_offer_has_no_confirmation(self):
        o=prepare_readonly_offer(calendar(),source(),clinic_id='clinic1',allowed_calendar_ids=('cal1',),now=NOW)
        self.assertEqual(o['available_count'],1)
        self.assertTrue(o['requires_fresh_provider_read_before_second_click'])
        self.assertFalse(o['verified_by_google_here'])
        self.assertFalse(o['booking_performed'])
    def test_other_clinic_blocked(self):
        with self.assertRaises(PermissionError):prepare_readonly_offer(calendar(),source('clinic2'),clinic_id='clinic1',allowed_calendar_ids=('cal1',),now=NOW)
    def test_cross_tenant_view_blocked(self):
        with self.assertRaises(PermissionError):prepare_readonly_offer(calendar('clinic2'),source(),clinic_id='clinic1',allowed_calendar_ids=('cal1',),now=NOW)
    def test_revocation_blocks(self):
        with self.assertRaises(PermissionError):prepare_readonly_offer(calendar(),source(revoked=True),clinic_id='clinic1',allowed_calendar_ids=('cal1',),now=NOW)
    def test_no_read_scope_blocks(self):
        with self.assertRaises(PermissionError):prepare_readonly_offer(calendar(),source(read_scope_attested=False),clinic_id='clinic1',allowed_calendar_ids=('cal1',),now=NOW)
    def test_wrong_calendar_blocks(self):
        with self.assertRaises(PermissionError):prepare_readonly_offer(calendar(),source(),clinic_id='clinic1',allowed_calendar_ids=('other',),now=NOW)
    def test_empty_allowlist_blocks(self):
        with self.assertRaises(PermissionError):prepare_readonly_offer(calendar(),source(),clinic_id='clinic1',allowed_calendar_ids=(),now=NOW)
    def test_stale_source_blocks(self):
        with self.assertRaises(ValueError):prepare_readonly_offer(calendar(),source(synced_at=NOW-timedelta(minutes=6)),clinic_id='clinic1',allowed_calendar_ids=('cal1',),now=NOW)
    def test_source_and_snapshot_out_of_sync(self):
        with self.assertRaises(ValueError):prepare_readonly_offer(calendar(),source(synced_at=NOW-timedelta(minutes=2)),clinic_id='clinic1',allowed_calendar_ids=('cal1',),now=NOW)
    def test_snapshot_is_also_fresh(self):
        with self.assertRaises(ValueError):prepare_readonly_offer(calendar(fetched_at=NOW-timedelta(minutes=6)),source(synced_at=NOW-timedelta(minutes=6)),clinic_id='clinic1',allowed_calendar_ids=('cal1',),now=NOW)
    def test_invalid_provider_blocks(self):
        with self.assertRaises(ValueError):source(provider='unknown')
    def test_bad_revision_blocks(self):
        with self.assertRaises(ValueError):source(revision='rev with space')
    def test_boolean_flag_strict(self):
        with self.assertRaises(ValueError):source(read_scope_attested=1)
    def test_separate_confirmation_still_required(self):
        self.assertFalse(slots_for_choice(calendar(),now=NOW,mode='day',chosen='day:2026-10-21')['booking_performed'])
    def test_preference_after_agenda(self):
        self.assertTrue(preference_prompt(calendar(), now=NOW)['must_refresh_before_confirmation'])

class DashboardRound4(unittest.TestCase):
    def operator(self, **kwargs):
        p=dict(clinic_id='clinic1',role='owner',authenticated_upstream=True,session_fresh_upstream=True)
        p.update(kwargs); return ClinicOperator(**p)
    def test_owner_sees_aggregates_only(self):
        r=guarded_dashboard(self.operator(), requested_clinic_id='clinic1',totals=totals())
        self.assertEqual(r['status'],'aggregate_only');self.assertFalse(r['clinical_briefing_included'])
    def test_manager_allowed(self):
        self.assertEqual(guarded_dashboard(self.operator(role='manager'),requested_clinic_id='clinic1',totals=totals())['status'],'aggregate_only')
    def test_reception_not_allowed(self):
        with self.assertRaises(PermissionError):guarded_dashboard(self.operator(role='reception'),requested_clinic_id='clinic1',totals=totals())
    def test_professional_not_allowed_to_management(self):
        with self.assertRaises(PermissionError):guarded_dashboard(self.operator(role='professional'),requested_clinic_id='clinic1',totals=totals())
    def test_cross_tenant_blocked(self):
        with self.assertRaises(PermissionError):guarded_dashboard(self.operator(),requested_clinic_id='clinic2',totals=totals())
    def test_unauthenticated_blocked(self):
        with self.assertRaises(PermissionError):guarded_dashboard(self.operator(authenticated_upstream=False),requested_clinic_id='clinic1',totals=totals())
    def test_stale_session_blocked(self):
        with self.assertRaises(PermissionError):guarded_dashboard(self.operator(session_fresh_upstream=False),requested_clinic_id='clinic1',totals=totals())
    def test_emergency_stop_blocked(self):
        with self.assertRaises(PermissionError):guarded_dashboard(self.operator(emergency_paused=True),requested_clinic_id='clinic1',totals=totals())
    def test_small_cohort_suppressed(self):
        self.assertEqual(guarded_dashboard(self.operator(),requested_clinic_id='clinic1',totals=totals(filled_slots=3,net_new_bookings=2))['status'],'suppressed_low_volume')
    def test_invalid_bool_blocked(self):
        with self.assertRaises(ValueError):self.operator(authenticated_upstream=1)
    def test_briefing_has_exact_whitelist(self):
        o=professional_briefing({'motivo_consulta':'avaliação','tipo_consulta':'retorno','possui_exames':False,'quais_exames':[], 'telefone':'123', 'historico':'sensível'})
        self.assertEqual(set(o),{'motivo_consulta','tipo_consulta','possui_exames','quais_exames'})

class BillingRound4(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.billing=BillingLedger(Path(self.tmp.name)/'billing.db',hmac_key=KEY)
        self.receipts=ProviderReceiptLedger(Path(self.tmp.name)/'receipts.db',digest_key=KEY)
        self.billing.lock_month('clinic1','2026-10',SIMULATION_PLANS['essencial'])
        self.budget={'simulation_only':True,'review_required':False}
    def close(self, **kwargs):
        kw=dict(clinic_id='clinic1',month='2026-10',billing=self.billing,receipts=self.receipts,
                cost_review=self.budget,month_complete=True,disputes_resolved=True)
        kw.update(kwargs);return preview_month_close(**kw)
    def test_empty_month_preview_only(self):
        r=self.close();self.assertTrue(r['ready_for_human_review']);self.assertFalse(r['invoice_issued'])
        self.assertEqual(r['patients_unique'],0)
    def test_real_response_patient_counted_once(self):
        for mid in ('m1','m2','m3'):
            self.billing.record_delivery(clinic_id='clinic1',patient_external_id='patientA',message_id=mid,delivered_at=NOW,status='delivered',message_kind='patient_service_reply')
        self.assertEqual(self.close()['patients_unique'],1)
    def test_status_only_receipt_not_billed(self):
        raw=self._webhook('sent','wamid.1234','1792587600')
        sig='sha256='+hmac.new(APP,raw,hashlib.sha256).hexdigest()
        self.receipts.ingest(raw=raw,signature=sig,app_secret=APP,clinic_phone_ids={'clinic1':'10101'})
        self.assertEqual(self.close()['patients_unique'],0)
    def test_reminder_not_billed(self):
        self.billing.record_delivery(clinic_id='clinic1',patient_external_id='patientA',message_id='m1',delivered_at=NOW,status='delivered',message_kind='reminder')
        self.assertEqual(self.close()['patients_unique'],0)
    def test_different_month_not_mixed(self):
        self.billing.record_delivery(clinic_id='clinic1',patient_external_id='patientA',message_id='m1',delivered_at=NOW-timedelta(days=28),status='read',message_kind='patient_service_reply')
        self.assertEqual(self.close()['patients_unique'],0)
    def test_not_closed_blocked(self):
        self.assertIn('month_not_complete',self.close(month_complete=False)['blockers'])
    def test_dispute_window_blocked(self):
        self.assertIn('dispute_window_open',self.close(disputes_resolved=False)['blockers'])
    def test_margin_review_blocked(self):
        self.assertIn('economics_need_review',self.close(cost_review={'simulation_only':True,'review_required':True})['blockers'])
    def test_receipt_contradiction_blocked(self):
        for state,ts in [('delivered','1792587600'),('failed','1792587610')]:
            raw=self._webhook(state,'wamid.1234',ts)
            sig='sha256='+hmac.new(APP,raw,hashlib.sha256).hexdigest()
            self.receipts.ingest(raw=raw,signature=sig,app_secret=APP,clinic_phone_ids={'clinic1':'10101'})
        self.assertGreater(self.close()['receipts_conflicts'],0)
        self.assertIn('provider_conflicts',self.close()['blockers'])
    def test_billing_other_tenant_missing_contract(self):
        with self.assertRaises(LookupError):self.close(clinic_id='clinic2')
    def test_boolean_strict(self):
        with self.assertRaises(ValueError):self.close(month_complete=1)
    def test_budget_provenance_required(self):
        with self.assertRaises(ValueError):self.close(cost_review={'review_required':False})
    def test_no_auto_charge_with_completed_month(self):
        self.assertFalse(self.close()['charged'])
    @staticmethod
    def _webhook(status,mid,ts):
        return json.dumps({'object':'whatsapp_business_account','entry':[{'changes':[{'field':'messages','value':{
            'messaging_product':'whatsapp','metadata':{'phone_number_id':'10101'},
            'statuses':[{'id':mid,'status':status,'timestamp':ts}]}}]}]},separators=(',',':')).encode()

class FounderRound4(unittest.TestCase):
    lead=B2BLead('clinic-owner',business_contact_permission=True)
    plan=SIMULATION_PLANS['essencial']
    def calculate(self,**kwargs):
        p=dict(lead=self.lead,founder_position=1,plan=self.plan,projected_unique_patients=300,paid_month_number=1)
        p.update(kwargs);return founder_simulation(**p)
    def test_observer_zero_and_no_contacts(self):
        o=self.calculate(paid_month_number=0)
        self.assertEqual(o['estimated_total_brl'],'0.00');self.assertFalse(o['outreach_sent'])
    def test_first_three_paid_months_discount_base(self):
        for i in (1,2,3):
            o=self.calculate(paid_month_number=i)
            self.assertEqual(o['estimated_total_brl'],'348.50')
            self.assertEqual(o['discount_on_base_only'],'0.50')
    def test_fourth_month_full_price(self):
        self.assertEqual(self.calculate(paid_month_number=4)['estimated_total_brl'],'697.00')
    def test_excess_patients_are_not_discounted(self):
        self.assertEqual(self.calculate(projected_unique_patients=301)['estimated_total_brl'],'351.00')
    def test_clinic_position_3_allowed(self):
        self.assertEqual(self.calculate(founder_position=3)['founder_position'],3)
    def test_clinic_position_4_denied(self):
        with self.assertRaises(ValueError):self.calculate(founder_position=4)
    def test_contact_permission_denied(self):
        with self.assertRaises(PermissionError):self.calculate(lead=B2BLead('lead2'))
    def test_not_signed(self):
        self.assertFalse(self.calculate()['contract_signed'])
    def test_month_bool_rejected(self):
        with self.assertRaises(ValueError):self.calculate(paid_month_number=True)
    def test_negative_volume_rejected(self):
        with self.assertRaises(ValueError):self.calculate(projected_unique_patients=-1)

if __name__ == '__main__': unittest.main()
