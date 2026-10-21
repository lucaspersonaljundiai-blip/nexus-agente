"""OFFLINE monetary type guard: never coerce Boolean to price or discount.

A simulated NEXUS quote is not a live customer invoice.
"""
import sqlite3
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

from nexus_adaptacao.billing import BillingLedger, ClinicPlan, quote, suggest_plan

PLAN = ClinicPlan("testplan", Decimal("500.00"), 100, Decimal("2.50"))


class BooleanFinancialGuard(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name) / "billing.sqlite"
        self.billing = BillingLedger(self.db, hmac_key=b"f" * 40)

    def contract_count(self):
        with sqlite3.connect(self.db) as conn:
            return conn.execute(
                "SELECT COUNT(*) FROM monthly_contracts"
            ).fetchone()[0]

    def test_boolean_true_cannot_be_plan_base_price(self):
        with self.assertRaises(ValueError):
            ClinicPlan("x", True, 1, Decimal("1.00"))

    def test_boolean_false_cannot_be_plan_base_price(self):
        with self.assertRaises(ValueError):
            ClinicPlan("x", False, 1, Decimal("1.00"))

    def test_boolean_true_cannot_be_overage_price(self):
        with self.assertRaises(ValueError):
            ClinicPlan("x", Decimal("100.00"), 1, True)

    def test_boolean_false_cannot_be_overage_price(self):
        with self.assertRaises(ValueError):
            ClinicPlan("x", Decimal("100.00"), 1, False)

    def test_quote_rejects_true_as_discount_not_full_waiver(self):
        with self.assertRaises(ValueError):
            quote(PLAN, 105, base_discount=True)

    def test_quote_rejects_false_as_discount_not_implicit_zero(self):
        with self.assertRaises(ValueError):
            quote(PLAN, 105, base_discount=False)

    def test_quote_requires_explicit_boolean_for_observation(self):
        for flag in (0, 1, None, "true", "false", Decimal("1"), [], {}):
            with self.subTest(flag=repr(flag)), self.assertRaises(ValueError):
                quote(PLAN, 105, observation=flag)

    def test_true_observation_is_free_and_does_not_invoice(self):
        result = quote(PLAN, 105, observation=True)
        self.assertEqual(result["total_brl"], "0.00")
        self.assertTrue(result["simulation_only"])

    def test_false_observation_retains_base_plus_overage(self):
        result = quote(PLAN, 105, observation=False)
        self.assertEqual(result["total_brl"], "512.50")
        self.assertFalse(result["observation_free"])

    def test_decimal_discount_remains_valid(self):
        result = quote(PLAN, 105, base_discount=Decimal("0.10"))
        self.assertEqual(result["total_brl"], "462.50")

    def test_invalid_observer_flag_never_persists_month(self):
        for bad in (0, 1, "false", None):
            with self.subTest(bad=repr(bad)), self.assertRaises(ValueError):
                self.billing.lock_month("clinicA", "2026-10", PLAN,
                                        observation=bad)
        self.assertEqual(self.contract_count(), 0)

    def test_invalid_discount_never_persists_month(self):
        with self.assertRaises(ValueError):
            self.billing.lock_month("clinicA", "2026-10", PLAN,
                                    founder_base_discount=True)
        self.assertEqual(self.contract_count(), 0)

    def test_plan_suggestion_rejects_boolean_discount(self):
        with self.assertRaises(ValueError):
            suggest_plan(105, plans={"testplan": PLAN}, base_discount=True)

    def test_valid_month_snapshot_remains_locked(self):
        self.billing.lock_month("clinicA", "2026-10", PLAN,
                                founder_base_discount=Decimal("0.10"))
        with self.assertRaises(ValueError):
            self.billing.lock_month("clinicA", "2026-10", PLAN,
                                    observation=True,
                                    founder_base_discount=Decimal("0.10"))
        self.assertEqual(self.contract_count(), 1)
        self.assertEqual(self.billing.monthly_summary("clinicA", "2026-10")["total_brl"],
                         "450.00")


if __name__ == "__main__":
    unittest.main()
