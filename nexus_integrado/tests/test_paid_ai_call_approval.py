"""Paid AI approvals are offline-only and never spend Anthropic credits."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import sqlite3
import unittest

from nexus_adaptacao.paid_ai_call_approval import PaidAICallApproval


NOW = datetime(2026, 10, 21, 16, 0, tzinfo=timezone.utc)
OP = "ai-" + "a" * 32


class PaidAICallApprovalTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "approvals.sqlite"
        self.gate = PaidAICallApproval(self.path)

    def approve(self, **overrides):
        values = dict(clinic_id="clinica-A", operation_id=OP, provider="anthropic",
                      purpose_code="interpret_scheduling", model_id="claude-haiku-sim",
                      max_cost_usd="0.020000", now=NOW,
                      expires_at=NOW + timedelta(minutes=30),
                      owner_explicitly_authorized_upstream=True)
        values.update(overrides)
        return self.gate.approve(**values)

    def claim(self, **overrides):
        values = dict(clinic_id="clinica-A", operation_id=OP, provider="anthropic",
                      purpose_code="interpret_scheduling", model_id="claude-haiku-sim",
                      estimated_max_cost_usd="0.010000", now=NOW)
        values.update(overrides)
        return self.gate.claim(**values)

    def test_deny_by_default(self):
        with self.assertRaises(PermissionError):
            self.claim()

    def test_owner_must_approve_exactly_true(self):
        for flag in (False, None, 1, "yes"):
            with self.subTest(flag=flag), self.assertRaises(PermissionError):
                self.approve(owner_explicitly_authorized_upstream=flag)
        with self.assertRaises(PermissionError):
            self.claim()

    def test_one_time_approval_claim_and_reopen(self):
        out = self.approve()
        self.assertEqual(out["api_calls_made"], 0)
        self.assertTrue(out["simulation_only"])
        permit = self.claim()
        self.assertEqual(permit["state"], "claimed")
        self.assertEqual(permit["api_calls_made"], 0)
        reopened = PaidAICallApproval(self.path)
        with self.assertRaises(PermissionError):
            reopened.claim(clinic_id="clinica-A", operation_id=OP, provider="anthropic",
                           purpose_code="interpret_scheduling", model_id="claude-haiku-sim",
                           estimated_max_cost_usd="0.010000", now=NOW)

    def test_cross_clinic_claim_is_blocked(self):
        self.approve()
        with self.assertRaises(PermissionError):
            self.claim(clinic_id="clinica-B")
        self.assertEqual(self.claim()["state"], "claimed")

    def test_other_provider_is_blocked(self):
        with self.assertRaises(ValueError):
            self.approve(provider="openai")
        self.approve()
        with self.assertRaises(PermissionError):
            self.claim(provider="openai")

    def test_approval_is_pinned_to_exact_purpose_and_model(self):
        self.approve()
        with self.assertRaises(PermissionError):
            self.claim(purpose_code="administrative_faq")
        with self.assertRaises(PermissionError):
            self.claim(model_id="claude-sonnet-sim")
        self.assertEqual(self.claim()["state"], "claimed")

    def test_unknown_purpose_or_invalid_model_is_denied(self):
        with self.assertRaises(ValueError):
            self.approve(purpose_code="clinical_diagnosis")
        with self.assertRaises(ValueError):
            self.approve(model_id="invalid model with spaces")
        self.approve()
        with self.assertRaises(PermissionError):
            self.claim(purpose_code="clinical_diagnosis")
        with self.assertRaises(ValueError):
            self.claim(model_id="invalid model with spaces")
        self.assertEqual(self.claim()["state"], "claimed")

    def test_over_estimate_does_not_consume_grant(self):
        self.approve()
        with self.assertRaises(PermissionError):
            self.claim(estimated_max_cost_usd="0.020001")
        self.assertEqual(self.claim(estimated_max_cost_usd="0.020000")["state"],
                         "claimed")

    def test_expiration_is_fail_closed(self):
        self.approve()
        with self.assertRaises(PermissionError):
            self.claim(now=NOW + timedelta(minutes=30))
        with self.assertRaises(PermissionError):
            self.claim(now=NOW + timedelta(hours=1))

    def test_approval_is_valid_at_most_24_hours(self):
        for deadline in (NOW, NOW - timedelta(seconds=1),
                         NOW + timedelta(days=1, seconds=1)):
            with self.subTest(deadline=deadline), self.assertRaises(ValueError):
                self.approve(expires_at=deadline)

    def test_malformed_money_and_boolean_rejected(self):
        for amount in (0, -0.01, "NaN", "Infinity", True, "5.0000001", "6", ""):
            with self.subTest(amount=amount), self.assertRaises(ValueError):
                self.approve(max_cost_usd=amount)
        self.approve()
        for amount in (False, "NaN", "-1", "5.0000001"):
            with self.subTest(estimate=amount), self.assertRaises(ValueError):
                self.claim(estimated_max_cost_usd=amount)

    def test_timezone_is_mandatory(self):
        with self.assertRaises(ValueError):
            self.approve(now=NOW.replace(tzinfo=None))
        self.approve()
        with self.assertRaises(ValueError):
            self.claim(now=NOW.replace(tzinfo=None))

    def test_operation_id_is_opaque_and_validated(self):
        with self.assertRaises(ValueError):
            self.approve(operation_id="telefone-11987654321")
        with self.assertRaises(ValueError):
            self.claim(operation_id="other-id")

    def test_reapproval_of_same_operation_is_blocked(self):
        self.approve()
        with self.assertRaises(ValueError):
            self.approve()
        with self.assertRaises(ValueError):
            self.approve(max_cost_usd="1")

    def test_owner_can_revoke_only_unclaimed_approval(self):
        self.approve()
        with self.assertRaises(PermissionError):
            self.gate.revoke(clinic_id="clinica-A", operation_id=OP,
                             owner_explicitly_authorized_upstream=False)
        result = self.gate.revoke(
            clinic_id="clinica-A", operation_id=OP,
            owner_explicitly_authorized_upstream=True)
        self.assertEqual(result["state"], "revoked")
        with self.assertRaises(PermissionError):
            self.claim()

    def test_claimed_grant_requires_reconciliation_not_revocation(self):
        self.approve()
        self.claim()
        with self.assertRaises(PermissionError):
            self.gate.revoke(clinic_id="clinica-A", operation_id=OP,
                             owner_explicitly_authorized_upstream=True)

    def test_parallel_claim_allows_exactly_one(self):
        self.approve()
        def try_claim(_):
            try:
                return self.claim()["state"]
            except PermissionError:
                return "blocked"
        with ThreadPoolExecutor(max_workers=5) as pool:
            outcomes = list(pool.map(try_claim, range(5)))
        self.assertEqual(outcomes.count("claimed"), 1)
        self.assertEqual(outcomes.count("blocked"), 4)

    def test_db_stores_no_text_or_tokens(self):
        self.approve()
        with sqlite3.connect(self.path) as db:
            columns = [row[1] for row in db.execute(
                "PRAGMA table_info(paid_ai_approvals)")]
        self.assertEqual(columns, ["clinic_id", "operation_id", "provider",
                                   "purpose_code", "model_id", "max_micro_usd",
                                   "expires_at", "state"])


if __name__ == "__main__":
    unittest.main()
