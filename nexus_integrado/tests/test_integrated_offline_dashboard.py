"""Clinic-level simulated management dashboard from real offline SQLite ledgers."""
from dataclasses import replace
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
import tempfile
import unittest

from nexus_adaptacao.aggregate_metrics import PeriodTotals
from nexus_adaptacao.billing import BillingLedger, ClinicPlan
from nexus_adaptacao.clinic_access import ClinicOperator
from nexus_adaptacao.integrated_offline_dashboard import (
    read_six_fronts_offline_clinic_dashboard,
)
from nexus_adaptacao.message_cost_ledger import MessageCostLedger
from nexus_adaptacao.provider_receipts import ProviderReceiptLedger


class IntegratedManagementTests(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        base=Path(t.name)
        self.billing=BillingLedger(base/"billing.db",hmac_key=b"b"*40)
        self.receipts=ProviderReceiptLedger(base/"receipts.db",digest_key=b"r"*40)
        self.cost=MessageCostLedger(base/"cost.db")
        self.billing.lock_month(
            "clinicA","2026-10",
            ClinicPlan("essencial",Decimal("697.00"),300,Decimal("2.50")))
        self.cost.reserve(
            clinic_id="clinicA",month="2026-10",intent_id="op-"+"1"*32,
            estimated_brl="0.050000",monthly_cap_brl="1.000000")
        self.operator=ClinicOperator("clinicA","manager",True,True)
        self.totals=PeriodTotals(100,60,10,5,20,10,6,4,2)

    def dashboard(self, **kwargs):
        args=dict(
            operator=self.operator,requested_clinic_id="clinicA",
            totals=self.totals,month="2026-10",billing=self.billing,
            receipts=self.receipts,internal_costs=self.cost,
            cost_review={"simulation_only":True,"review_required":False},
            month_complete=True,disputes_resolved=True)
        args.update(kwargs)
        return read_six_fronts_offline_clinic_dashboard(**args)

    def settle(self,cost="0.030000"):
        self.cost.settle(clinic_id="clinicA",intent_id="op-"+"1"*32,
                         actual_brl=cost,authenticated_receipt=True)

    def test_01_pending_message_cost_blocks_month_close(self):
        out=self.dashboard()
        self.assertFalse(out["accounting_ready_for_human_review"])
        self.assertIn("unsettled_message_cost_reservations",
                      out["accounting_blockers"])
        self.assertEqual(out["internal_cost_used_brl"],"0.050000")

    def test_02_settled_budget_and_month_ready_for_human_review_only(self):
        self.settle()
        out=self.dashboard()
        self.assertTrue(out["accounting_ready_for_human_review"])
        self.assertEqual(out["accounting_blockers"],[])
        self.assertFalse(out["real_pilot_authorized"])
        self.assertEqual(out["invoices_issued"],0)

    def test_03_aggregate_occupancy_and_cancel_recovery_visible(self):
        self.settle()
        out=self.dashboard()
        self.assertEqual(out["agenda_metrics_status"],"aggregate_only")
        self.assertEqual(out["agenda_metrics"]["utilization_pct"],"60.00")
        self.assertEqual(out["agenda_metrics"]["cancellation_recovery_pct"],"50.00")
        self.assertTrue(out["no_message_based_customer_billing"])

    def test_04_small_cohort_suppresses_patient_numbers_and_revenue(self):
        self.settle()
        small=PeriodTotals(4,3,0,0,0,0,2,0,0)
        out=self.dashboard(totals=small)
        self.assertEqual(out["agenda_metrics_status"],"suppressed_low_volume")
        self.assertTrue(out["small_patient_cohort_suppressed"])
        self.assertIsNone(out["unique_patients_served_in_mock_month"])
        self.assertIsNone(out["simulated_statement_estimate_brl"])
        self.assertIsNone(out["agenda_metrics"])

    def test_05_manager_can_view_only_own_clinic(self):
        self.settle()
        with self.assertRaises(PermissionError):
            self.dashboard(requested_clinic_id="clinicB")

    def test_06_other_clinic_is_denied_before_financial_ledger_access(self):
        with self.assertRaises(PermissionError):
            self.dashboard(requested_clinic_id="clinicB",billing=None)

    def test_07_reception_is_not_a_financial_report_role(self):
        with self.assertRaises(PermissionError):
            self.dashboard(operator=replace(self.operator,role="reception"))

    def test_08_professional_is_not_a_financial_report_role(self):
        with self.assertRaises(PermissionError):
            self.dashboard(operator=replace(self.operator,role="professional"))

    def test_09_operator_paused_denied(self):
        with self.assertRaises(PermissionError):
            self.dashboard(operator=replace(self.operator,emergency_paused=True))

    def test_10_expired_operator_session_denied(self):
        with self.assertRaises(PermissionError):
            self.dashboard(operator=replace(self.operator,session_fresh_upstream=False))

    def test_11_unconfigured_cost_budget_blocks_month(self):
        alternate=MessageCostLedger(Path(self.cost.path).parent/"new-cost.db")
        out=self.dashboard(internal_costs=alternate)
        self.assertIn("internal_budget_not_configured",out["accounting_blockers"])
        self.assertFalse(out["accounting_ready_for_human_review"])

    def test_12_cost_overrun_blocks_month_close_even_after_settlement(self):
        self.settle(cost="3.000000")
        out=self.dashboard()
        self.assertIn("internal_cost_overrun",out["accounting_blockers"])
        self.assertEqual(out["internal_cost_used_brl"],"3.000000")

    def test_13_delivery_unknown_requires_manual_review(self):
        self.cost.hold_uncertain(
            clinic_id="clinicA",intent_id="op-"+"1"*32)
        out=self.dashboard()
        self.assertIn("uncertain_message_costs",out["accounting_blockers"])

    def test_14_actual_service_counts_unique_patients_not_messages(self):
        self.settle()
        stamp=datetime(2026,10,21,12,tzinfo=timezone.utc)
        for mid in ("fictional-message-1","fictional-message-2"):
            self.billing.record_delivery(
                clinic_id="clinicA",patient_external_id="fake_patient",
                message_id=mid,delivered_at=stamp,status="delivered",
                message_kind="patient_service_reply")
        out=self.dashboard()
        # 100 slots are NOT proof of 10 distinct service patients.
        # The sensitive tiny patient cohort must remain suppressed.
        self.assertIsNone(out["unique_patients_served_in_mock_month"])
        self.assertIsNone(out["simulated_statement_estimate_brl"])
        self.assertTrue(out["actual_unique_patient_cohort_below_threshold"])
        self.assertEqual(out["internal_cost_used_brl"],"0.030000")
        self.assertNotIn("fake_patient",repr(out))

    def record_patients(self, count):
        stamp=datetime(2026,10,21,12,tzinfo=timezone.utc)
        for i in range(count):
            self.billing.record_delivery(
                clinic_id="clinicA",
                patient_external_id=f"synthetic-patient-{i}",
                message_id=f"synthetic-service-{i}",
                delivered_at=stamp,status="delivered",
                message_kind="patient_service_reply")

    def test_21_large_agenda_zero_patients_suppresses_financial_count(self):
        self.settle()
        out=self.dashboard()
        self.assertEqual(out["agenda_metrics_status"],"aggregate_only")
        self.assertEqual(out["agenda_metrics"]["utilization_pct"],"60.00")
        self.assertTrue(out["actual_unique_patient_cohort_below_threshold"])
        self.assertIsNone(out["unique_patients_served_in_mock_month"])
        self.assertIsNone(out["simulated_statement_estimate_brl"])

    def test_22_one_patient_with_large_calendar_does_not_reveal_count(self):
        self.settle()
        self.record_patients(1)
        out=self.dashboard()
        self.assertEqual(out["agenda_metrics_status"],"aggregate_only")
        self.assertIsNone(out["unique_patients_served_in_mock_month"])
        self.assertIsNone(out["simulated_statement_estimate_brl"])
        self.assertTrue(out["small_patient_cohort_suppressed"])

    def test_23_nine_patients_is_below_default_threshold(self):
        self.settle()
        self.record_patients(9)
        out=self.dashboard()
        self.assertIsNone(out["unique_patients_served_in_mock_month"])
        self.assertTrue(out["actual_unique_patient_cohort_below_threshold"])

    def test_24_ten_patients_passes_default_threshold(self):
        self.settle()
        self.record_patients(10)
        out=self.dashboard()
        self.assertEqual(out["unique_patients_served_in_mock_month"],10)
        self.assertEqual(out["simulated_statement_estimate_brl"],"697.00")
        self.assertFalse(out["small_patient_cohort_suppressed"])
        self.assertFalse(out["actual_unique_patient_cohort_below_threshold"])

    def test_25_duplicate_messages_never_inflate_patient_cohort(self):
        self.settle()
        self.record_patients(9)
        self.billing.record_delivery(
            clinic_id="clinicA",patient_external_id="synthetic-patient-0",
            message_id="second-delivery-for-same-person",
            delivered_at=datetime(2026,10,21,12,tzinfo=timezone.utc),
            status="delivered",message_kind="patient_service_reply")
        out=self.dashboard()
        self.assertIsNone(out["unique_patients_served_in_mock_month"])
        self.assertTrue(out["actual_unique_patient_cohort_below_threshold"])

    def test_26_cohort_threshold_can_be_configured_higher(self):
        self.settle()
        self.record_patients(10)
        out=self.dashboard(minimum_cohort=20)
        self.assertIsNone(out["unique_patients_served_in_mock_month"])
        self.assertTrue(out["actual_unique_patient_cohort_below_threshold"])

    def test_27_cohort_threshold_can_be_configured_lower(self):
        self.settle()
        self.record_patients(5)
        out=self.dashboard(minimum_cohort=5)
        self.assertEqual(out["unique_patients_served_in_mock_month"],5)
        self.assertFalse(out["actual_unique_patient_cohort_below_threshold"])

    def test_28_ten_patients_with_tiny_agenda_still_suppressed(self):
        self.settle()
        self.record_patients(10)
        tiny=PeriodTotals(4,3,0,0,0,0,2,0,0)
        out=self.dashboard(totals=tiny)
        self.assertIsNone(out["unique_patients_served_in_mock_month"])
        self.assertIsNone(out["simulated_statement_estimate_brl"])
        self.assertFalse(out["actual_unique_patient_cohort_below_threshold"])
        self.assertTrue(out["small_patient_cohort_suppressed"])

    def test_29_suppressed_patient_cohort_does_not_bypass_cost_reconciliation(self):
        self.record_patients(1)
        out=self.dashboard()
        self.assertIsNone(out["unique_patients_served_in_mock_month"])
        self.assertIn("unsettled_message_cost_reservations",out["accounting_blockers"])
        self.assertFalse(out["accounting_ready_for_human_review"])

    def test_30_cohort_suppression_does_not_change_private_billing_ledger(self):
        self.settle()
        self.record_patients(9)
        before=self.billing.monthly_summary("clinicA","2026-10")
        self.assertIsNone(self.dashboard()["unique_patients_served_in_mock_month"])
        after=self.billing.monthly_summary("clinicA","2026-10")
        self.assertEqual(before,after)
        self.assertEqual(after["patients_served"],9)

    def test_31_financial_summary_does_not_include_patient_identifiers(self):
        self.settle()
        self.record_patients(10)
        report=repr(self.dashboard())
        self.assertNotIn("synthetic-patient-",report)
        self.assertNotIn("synthetic-service-",report)

    def test_32_cross_clinic_access_still_denied_with_suppressed_cohort(self):
        self.record_patients(1)
        with self.assertRaises(PermissionError):
            self.dashboard(requested_clinic_id="clinicB")

    def test_15_month_incomplete_blocks_close_but_not_aggregate_kpi(self):
        self.settle()
        out=self.dashboard(month_complete=False)
        self.assertIn("month_not_complete",out["accounting_blockers"])
        self.assertEqual(out["agenda_metrics"]["utilization_pct"],"60.00")

    def test_16_disputed_month_blocks_close(self):
        self.settle()
        out=self.dashboard(disputes_resolved=False)
        self.assertIn("dispute_window_open",out["accounting_blockers"])

    def test_17_monthly_cost_review_blocks_close(self):
        self.settle()
        out=self.dashboard(cost_review={
            "simulation_only":True,"review_required":True})
        self.assertIn("economics_need_review",out["accounting_blockers"])

    def test_18_report_contains_no_clinical_text_or_contact_pii(self):
        self.settle()
        out=self.dashboard()
        for secret in ("fake_patient","test-person","phone_number_id",
                       "clinical_reason","exam_details"):
            self.assertNotIn(secret,repr(out))
        self.assertTrue(out["medical_briefing_included"] is False)

    def test_19_reading_report_does_not_update_ledgers(self):
        self.settle()
        before=self.cost.month_summary(clinic_id="clinicA",month="2026-10")
        first=self.dashboard()
        second=self.dashboard()
        after=self.cost.month_summary(clinic_id="clinicA",month="2026-10")
        self.assertEqual(first,second)
        self.assertEqual(before,after)

    def test_20_owner_also_allowed_with_session(self):
        self.settle()
        out=self.dashboard(operator=replace(self.operator,role="owner"))
        self.assertEqual(out["clinic_id"],"clinicA")
        self.assertEqual(out["invoices_issued"],0)


if __name__=="__main__":
    unittest.main()
