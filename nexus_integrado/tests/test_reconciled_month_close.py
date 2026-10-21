"""Conservative offline close: unique patients are separate from message costs."""
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
import tempfile
import unittest

from nexus_adaptacao.billing import BillingLedger, ClinicPlan
from nexus_adaptacao.billing_close import preview_reconciled_month_close
from nexus_adaptacao.message_cost_ledger import MessageCostLedger
from nexus_adaptacao.provider_receipts import ProviderReceiptLedger


class ReconciledMonthCloseTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        self.billing = BillingLedger(base / "billing.sqlite", hmac_key=b"b"*40)
        self.receipts = ProviderReceiptLedger(base / "status.sqlite", digest_key=b"r"*40)
        self.internal = MessageCostLedger(base / "cost.sqlite")
        self.plan = ClinicPlan("essencial", Decimal("697.00"), 300, Decimal("2.50"))
        self.billing.lock_month("clinicA", "2026-10", self.plan)
        self.params = dict(
            clinic_id="clinicA", month="2026-10", billing=self.billing,
            receipts=self.receipts, internal_costs=self.internal,
            cost_review={"simulation_only": True, "review_required": False},
            month_complete=True, disputes_resolved=True,
        )

    def run_close(self, **overrides):
        params = dict(self.params, **overrides)
        return preview_reconciled_month_close(**params)

    def reserve(self, n=1, **overrides):
        inputs = dict(
            clinic_id="clinicA", month="2026-10",
            intent_id="op-"+format(n,"032x"),
            estimated_brl="0.100000", monthly_cap_brl="1.000000")
        return self.internal.reserve(**dict(inputs,**overrides))

    def settle(self, n=1, **overrides):
        inputs = dict(
            clinic_id="clinicA", intent_id="op-"+format(n,"032x"),
            actual_brl="0.050000", authenticated_receipt=True)
        return self.internal.settle(**dict(inputs,**overrides))

    def test_unconfigured_internal_budget_blocks_close(self):
        output = self.run_close()
        self.assertFalse(output["ready_for_human_review"])
        self.assertIn("internal_budget_not_configured", output["blockers"])
        self.assertIsNone(output["internal_budget_brl"])
        self.assertFalse(output["internal_costs_reconciled"])

    def test_pending_cost_reservation_blocks_close(self):
        self.reserve()
        output = self.run_close()
        self.assertIn("unsettled_message_cost_reservations", output["blockers"])
        self.assertFalse(output["ready_for_human_review"])

    def test_settled_cost_allows_manual_review_not_invoice(self):
        self.reserve()
        self.settle()
        output = self.run_close()
        self.assertTrue(output["ready_for_human_review"])
        self.assertTrue(output["internal_costs_reconciled"])
        self.assertTrue(output["human_approval_still_required"])
        self.assertFalse(output["invoice_issued"])
        self.assertFalse(output["charged"])
        self.assertTrue(output["no_invoice_without_additional_authorization"])

    def test_provider_message_cost_is_not_customer_charge(self):
        self.reserve()
        self.settle()
        output = self.run_close()
        self.assertEqual(output["estimated_total_brl"], "697.00")
        self.assertEqual(output["internal_cost_used_brl"], "0.050000")
        self.assertTrue(output["charges_by_clinic_and_unique_patients_only"])
        self.assertEqual(output["provider_messages_billed_to_customer"], 0)

    def test_uncertain_delivery_blocks_close(self):
        self.reserve()
        self.internal.hold_uncertain(
            clinic_id="clinicA", intent_id="op-"+format(1,"032x"))
        output = self.run_close()
        self.assertIn("uncertain_message_costs", output["blockers"])
        self.assertFalse(output["ready_for_human_review"])

    def test_late_attested_receipt_resolves_uncertain_cost(self):
        self.reserve()
        self.internal.hold_uncertain(
            clinic_id="clinicA", intent_id="op-"+format(1,"032x"))
        self.assertFalse(self.run_close()["ready_for_human_review"])
        self.settle()
        self.assertTrue(self.run_close()["ready_for_human_review"])

    def test_actual_internal_overrun_blocks_even_when_cost_settled(self):
        self.reserve()
        self.settle(actual_brl="2.000000")
        output = self.run_close()
        self.assertIn("internal_cost_overrun", output["blockers"])
        self.assertFalse(output["ready_for_human_review"])
        self.assertEqual(output["internal_cost_used_brl"], "2.000000")

    def test_proven_unsent_message_releases_reservation(self):
        self.reserve()
        self.internal.release(
            clinic_id="clinicA", intent_id="op-"+format(1,"032x"),
            provider_confirmed_not_sent=True)
        output = self.run_close()
        self.assertTrue(output["ready_for_human_review"])
        self.assertEqual(output["internal_cost_used_brl"], "0.000000")

    def test_one_unsettled_intent_blocks_others_settled(self):
        self.reserve(1)
        self.reserve(2)
        self.settle(1)
        output = self.run_close()
        self.assertFalse(output["ready_for_human_review"])
        self.assertIn("unsettled_message_cost_reservations", output["blockers"])
        self.assertEqual(output["internal_cost_used_brl"], "0.150000")

    def test_patient_delivery_count_is_unique_and_not_message_cost(self):
        self.reserve()
        self.settle()
        stamp = datetime(2026, 10, 21, 15, 0, tzinfo=timezone.utc)
        for msg in ("service-1","service-2"):
            self.billing.record_delivery(
                clinic_id="clinicA", patient_external_id="test-patient-1",
                message_id=msg, delivered_at=stamp,
                status="delivered", message_kind="patient_service_reply")
        output = self.run_close()
        self.assertEqual(output["patients_unique"], 1)
        self.assertEqual(output["estimated_total_brl"], "697.00")
        self.assertEqual(output["internal_cost_used_brl"], "0.050000")
        self.assertEqual(output["provider_messages_billed_to_customer"], 0)

    def test_dispute_window_blocks_despite_settled_cost(self):
        self.reserve()
        self.settle()
        output = self.run_close(disputes_resolved=False)
        self.assertIn("dispute_window_open", output["blockers"])

    def test_incomplete_month_blocks_despite_settled_cost(self):
        self.reserve()
        self.settle()
        output = self.run_close(month_complete=False)
        self.assertIn("month_not_complete", output["blockers"])

    def test_financial_review_blocks_despite_settled_cost(self):
        self.reserve()
        self.settle()
        output = self.run_close(cost_review={
            "simulation_only": True, "review_required": True})
        self.assertIn("economics_need_review", output["blockers"])

    def test_invalid_cost_ledger_type_rejected(self):
        for invalid in (None, {}, object(), self.billing):
            with self.subTest(value=type(invalid)), self.assertRaises(TypeError):
                self.run_close(internal_costs=invalid)

    def test_other_clinic_budget_cannot_approve_unconfigured_clinic(self):
        self.internal.reserve(
            clinic_id="clinicB",month="2026-10",
            intent_id="op-"+format(1,"032x"),estimated_brl="0.010000",
            monthly_cap_brl="1.000000")
        self.internal.settle(
            clinic_id="clinicB",intent_id="op-"+format(1,"032x"),
            actual_brl="0.010000",authenticated_receipt=True)
        output = self.run_close()
        self.assertIn("internal_budget_not_configured", output["blockers"])
        self.assertFalse(output["ready_for_human_review"])

    def test_other_month_budget_cannot_approve_current_month(self):
        self.internal.reserve(
            clinic_id="clinicA",month="2026-11",
            intent_id="op-"+format(2,"032x"),estimated_brl="0.010000",
            monthly_cap_brl="1.000000")
        output = self.run_close()
        self.assertIn("internal_budget_not_configured", output["blockers"])

    def test_summary_contains_no_patient_or_message_identifier(self):
        self.reserve()
        self.settle()
        output = self.run_close()
        content = repr(output)
        self.assertNotIn("test-patient-", content)
        self.assertNotIn("op-"+format(1,"032x"), content)
        self.assertNotIn("service-1", content)

    def test_close_is_read_only_and_idempotent(self):
        self.reserve()
        self.settle()
        before = self.internal.month_summary(clinic_id="clinicA",month="2026-10")
        x = self.run_close()
        y = self.run_close()
        after = self.internal.month_summary(clinic_id="clinicA",month="2026-10")
        self.assertEqual(x,y)
        self.assertEqual(before,after)
        self.assertFalse(x["invoice_issued"])


if __name__ == "__main__":
    unittest.main()
