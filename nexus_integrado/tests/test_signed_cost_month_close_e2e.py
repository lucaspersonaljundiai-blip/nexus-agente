"""End-to-end OFFLINE reconciliation: signed mock result -> internal budget -> month review.

No Meta/Google credentials, patient data, external request, or payment.
"""
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import hmac
import json
from pathlib import Path
import tempfile
import unittest

from nexus_adaptacao.billing import BillingLedger, ClinicPlan
from nexus_adaptacao.billing_close import preview_reconciled_month_close
from nexus_adaptacao.cost_receipt_sandbox import (
    OfflineCostReceiptGateway, mock_message_id_for_intent,
)
from nexus_adaptacao.message_cost_ledger import MessageCostLedger
from nexus_adaptacao.provider_receipts import ProviderReceiptLedger


KEY = b"offline-signed-test-fixture-" + b"x"*40
WHEN = datetime(2026, 10, 21, 15, 0, tzinfo=timezone.utc)
OP = "op-" + "1"*32


class SignedCostMonthlyFlowTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root=Path(tmp.name)
        self.billing=BillingLedger(root/"billing.sqlite",hmac_key=b"b"*40)
        self.billing.lock_month(
            "clinicA","2026-10",
            ClinicPlan("essencial",Decimal("697.00"),300,Decimal("2.50")))
        self.receipts=ProviderReceiptLedger(root/"receipts.sqlite",digest_key=b"r"*40)
        self.costs=MessageCostLedger(root/"cost.sqlite")
        self.gateway=OfflineCostReceiptGateway(
            self.costs,clinic_id="clinicA",fixture_signing_key=KEY)
        self.costs.reserve(
            clinic_id="clinicA",month="2026-10",intent_id=OP,
            estimated_brl="0.050000",monthly_cap_brl="0.100000")

    def close(self):
        return preview_reconciled_month_close(
            clinic_id="clinicA",month="2026-10",billing=self.billing,
            receipts=self.receipts,internal_costs=self.costs,
            cost_review={"simulation_only":True,"review_required":False},
            month_complete=True,disputes_resolved=True)

    def signed(self, status, actual="0.000000", operation=OP, clinic="clinicA"):
        payload={
            "kind":"nexus.mock.transport_cost.v1",
            "clinic_id":clinic,"operation_id":operation,
            "message_id":mock_message_id_for_intent(
                fixture_signing_key=KEY,clinic_id=clinic,operation_id=operation),
            "status":status,"actual_brl":actual,
            "occurred_at":WHEN.isoformat(),
        }
        raw=json.dumps(payload,sort_keys=True,separators=(",",":")).encode("utf-8")
        signature="sha256="+hmac.new(KEY,raw,hashlib.sha256).hexdigest()
        return raw,signature

    def apply(self, status, actual="0.000000", **kwargs):
        raw,signature=self.signed(status,actual,**kwargs)
        return self.gateway.ingest(raw=raw,signature=signature,now=WHEN)

    def test_01_unsettled_send_blocks_close(self):
        x=self.close()
        self.assertFalse(x["ready_for_human_review"])
        self.assertIn("unsettled_message_cost_reservations",x["blockers"])
        self.assertEqual(x["patients_unique"],0)

    def test_02_signed_mock_accepted_unblocks_review_not_payment(self):
        before=self.close()
        self.assertFalse(before["ready_for_human_review"])
        result=self.apply("accepted","0.020000")
        self.assertFalse(result["real_provider_authenticated"])
        after=self.close()
        self.assertTrue(after["ready_for_human_review"])
        self.assertEqual(after["internal_cost_used_brl"],"0.020000")
        self.assertEqual(after["provider_messages_billed_to_customer"],0)
        self.assertFalse(after["invoice_issued"])

    def test_03_unknown_quarantine_then_late_verified_mock_receipt(self):
        self.apply("unknown")
        held=self.close()
        self.assertIn("uncertain_message_costs",held["blockers"])
        self.assertEqual(held["internal_cost_used_brl"],"0.050000")
        self.apply("accepted","0.030000")
        closed=self.close()
        self.assertTrue(closed["ready_for_human_review"])
        self.assertEqual(closed["internal_cost_used_brl"],"0.030000")

    def test_04_failed_before_send_can_release_cost_not_service_count(self):
        self.apply("failed_before_send")
        final=self.close()
        self.assertTrue(final["ready_for_human_review"])
        self.assertEqual(final["internal_cost_used_brl"],"0.000000")
        self.assertEqual(final["patients_unique"],0)

    def test_05_forged_cost_receipt_does_not_release_reserved_budget(self):
        raw,signature=self.signed("accepted","0.020000")
        forged=raw.replace(b"0.020000",b"0.000000")
        with self.assertRaises(PermissionError):
            self.gateway.ingest(raw=forged,signature=signature,now=WHEN)
        self.assertFalse(self.close()["ready_for_human_review"])

    def test_06_actual_overrun_blocks_close_without_hide_cost(self):
        self.apply("accepted","0.250000")
        report=self.close()
        self.assertFalse(report["ready_for_human_review"])
        self.assertIn("internal_cost_overrun",report["blockers"])
        self.assertEqual(report["internal_cost_used_brl"],"0.250000")

    def test_07_one_patient_two_service_deliveries_counts_only_one(self):
        self.apply("accepted","0.020000")
        for id in ("service-1","service-2"):
            self.billing.record_delivery(
                clinic_id="clinicA",patient_external_id="test-person-1",
                message_id=id,delivered_at=WHEN,status="delivered",
                message_kind="patient_service_reply")
        report=self.close()
        self.assertEqual(report["patients_unique"],1)
        self.assertEqual(report["estimated_total_brl"],"697.00")
        self.assertEqual(report["provider_messages_billed_to_customer"],0)
        self.assertTrue(report["ready_for_human_review"])

    def test_08_signed_other_clinic_cannot_settle_this_month(self):
        raw,signature=self.signed(
            "accepted","0.020000",clinic="clinicB")
        with self.assertRaises(PermissionError):
            self.gateway.ingest(raw=raw,signature=signature,now=WHEN)
        self.assertIn("unsettled_message_cost_reservations",self.close()["blockers"])


if __name__ == "__main__":
    unittest.main()
