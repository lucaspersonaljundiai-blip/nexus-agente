"""End-to-end OFFLINE atomic owner consent + Claude spending budget tests."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import sqlite3
import unittest

from nexus_adaptacao.paid_ai_atomic_gate import OfflineAtomicAISpendGate

NOW = datetime(2026, 10, 21, 15, 0, tzinfo=timezone.utc)  # 12:00 São Paulo
MONTH = "2026-10"
A, B = "clinic-A", "clinic-B"
ONE = "ai-" + "a" * 32
TWO = "ai-" + "b" * 32


class OfflineAtomicAISpendGateTests(unittest.TestCase):
    def setUp(self):
        d = TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.path = Path(d.name) / "one_database.sqlite"
        self.gate = OfflineAtomicAISpendGate(self.path)

    def budgets(self, project="0.070000", clinic_a="0.040000",
                clinic_b="0.050000"):
        self.gate.budgets.configure_month(month=MONTH, project_cap_usd=project)
        self.gate.budgets.configure_clinic(
            month=MONTH, clinic_id=A, clinic_cap_usd=clinic_a)
        self.gate.budgets.configure_clinic(
            month=MONTH, clinic_id=B, clinic_cap_usd=clinic_b)

    def approve(self, *, clinic=A, operation=ONE, amount="0.020000",
                purpose="interpret_scheduling", model="claude-haiku-sim",
                expiry=None, owner=True):
        return self.gate.approvals.approve(
            clinic_id=clinic, operation_id=operation, provider="anthropic",
            purpose_code=purpose, model_id=model, max_cost_usd=amount,
            now=NOW, expires_at=expiry or NOW+timedelta(minutes=30),
            owner_explicitly_authorized_upstream=owner)

    def claim(self, *, clinic=A, operation=ONE, estimate="0.015000",
              purpose="interpret_scheduling", model="claude-haiku-sim",
              month=MONTH, provider="anthropic", now=NOW):
        return self.gate.claim_approved_budget(
            month=month, clinic_id=clinic, operation_id=operation,
            provider=provider, purpose_code=purpose, model_id=model,
            estimated_max_cost_usd=estimate, now=now)

    def test_default_denies_without_approval_or_budget(self):
        with self.assertRaises(PermissionError):
            self.claim()
        self.assertEqual(self.gate.inspect_mock(clinic_id=A,operation_id=ONE),
                         {"approval_state":None,"budget_state":None,
                          "provider_calls_made":0,"simulation_only":True})

    def test_explicit_approval_without_budget_denies_atomically(self):
        self.approve()
        with self.assertRaises(PermissionError):
            self.claim()
        self.assertEqual(self.gate.inspect_mock(clinic_id=A,operation_id=ONE)
                         ["approval_state"], "approved")

    def test_explicit_approval_and_both_budgets_claim_in_one_step(self):
        self.budgets()
        self.approve()
        allowed = self.claim()
        self.assertTrue(allowed["allowed"])
        self.assertTrue(allowed["owner_approval_claimed"])
        self.assertTrue(allowed["both_budgets_reserved"])
        self.assertFalse(allowed["production_approved"])
        self.assertEqual(allowed["provider_calls_made"], 0)
        self.assertEqual(allowed["global_remaining_usd"], "0.055000")
        self.assertEqual(allowed["clinic_remaining_usd"], "0.025000")
        self.assertEqual(self.gate.inspect_mock(clinic_id=A,operation_id=ONE)
                         ["approval_state"], "claimed")
        self.assertEqual(self.gate.inspect_mock(clinic_id=A,operation_id=ONE)
                         ["budget_state"], "reserved")

    def test_approval_expiration_does_not_hold_budget(self):
        self.budgets()
        self.approve(expiry=NOW+timedelta(minutes=10))
        with self.assertRaises(PermissionError):
            self.claim(now=NOW+timedelta(minutes=10))
        self.assertEqual(self.gate.budgets.snapshot(month=MONTH)
                         ["global_used_usd"], "0.000000")

    def test_mismatched_purpose_or_model_preserves_grant_and_budget(self):
        self.budgets()
        self.approve()
        for changes in ({"purpose":"administrative_faq"},
                        {"model":"claude-sonnet-sim"},
                        {"provider":"other"}):
            with self.subTest(changes=changes), self.assertRaises(PermissionError):
                self.claim(**changes)
        self.assertEqual(self.gate.inspect_mock(clinic_id=A,operation_id=ONE)
                         ["approval_state"], "approved")
        self.assertTrue(self.claim()["allowed"])

    def test_cross_clinic_grant_is_never_interchangeable(self):
        self.budgets()
        self.approve()
        with self.assertRaises(PermissionError):
            self.claim(clinic=B)
        self.assertEqual(self.gate.budgets.snapshot(month=MONTH)
                         ["global_used_usd"], "0.000000")
        self.assertTrue(self.claim()["allowed"])

    def test_over_approval_estimate_does_not_claim(self):
        self.budgets()
        self.approve(amount="0.010000")
        with self.assertRaises(PermissionError):
            self.claim(estimate="0.010001")
        self.assertEqual(self.gate.inspect_mock(clinic_id=A,operation_id=ONE)
                         ["approval_state"], "approved")
        self.assertTrue(self.claim(estimate="0.010000")["allowed"])

    def test_global_budget_failure_retains_owner_grant(self):
        self.budgets(project="0.020000", clinic_a="0.020000",
                     clinic_b="0.020000")
        self.approve(operation=ONE, amount="0.020000")
        self.approve(clinic=B, operation=TWO, amount="0.020000")
        self.assertTrue(self.claim(estimate="0.020000")["allowed"])
        refused = self.claim(clinic=B, operation=TWO,estimate="0.015000")
        self.assertFalse(refused["allowed"])
        self.assertEqual(refused["reason"], "global_limit")
        self.assertTrue(refused["owner_approval_preserved"])
        states = self.gate.inspect_mock(clinic_id=B,operation_id=TWO)
        self.assertEqual(states["approval_state"], "approved")
        self.assertIsNone(states["budget_state"])

    def test_clinic_budget_failure_retains_owner_grant(self):
        self.budgets(project="0.100000", clinic_a="0.010000")
        self.approve(amount="0.020000")
        out = self.claim(estimate="0.015000")
        self.assertFalse(out["allowed"])
        self.assertEqual(out["reason"], "clinic_limit")
        self.assertEqual(self.gate.inspect_mock(clinic_id=A,operation_id=ONE)
                         ["approval_state"], "approved")

    def test_replay_cannot_claim_or_double_reserve(self):
        self.budgets()
        self.approve()
        self.claim()
        with self.assertRaises(PermissionError):
            self.claim()
        self.assertEqual(self.gate.budgets.snapshot(month=MONTH)
                         ["global_used_usd"], "0.015000")

    def test_survives_restart_with_claimed_and_reserved_in_lockstep(self):
        self.budgets()
        self.approve()
        self.claim()
        self.gate = OfflineAtomicAISpendGate(self.path)
        self.assertEqual(self.gate.inspect_mock(clinic_id=A,operation_id=ONE),
                         {"approval_state":"claimed","budget_state":"reserved",
                          "provider_calls_made":0,"simulation_only":True})
        with self.assertRaises(PermissionError):
            self.claim()

    def test_duplicate_legacy_manual_budget_reservation_blocks_claim(self):
        self.budgets()
        self.approve()
        self.gate.budgets.reserve_mock(month=MONTH,clinic_id=A,
                operation_id=ONE,estimated_max_usd="0.015000")
        with self.assertRaises(PermissionError):
            self.claim()
        self.assertEqual(self.gate.inspect_mock(clinic_id=A,operation_id=ONE)
                         ["approval_state"], "approved")

    def test_atomic_rollback_on_sqlite_failure_after_approval_update(self):
        self.budgets()
        self.approve()
        with sqlite3.connect(self.path) as db:
            db.execute("""CREATE TRIGGER deny_ai_insert BEFORE INSERT ON ai_project_intents
                BEGIN SELECT RAISE(ABORT, 'test injected failure'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            self.claim()
        states = self.gate.inspect_mock(clinic_id=A,operation_id=ONE)
        self.assertEqual(states["approval_state"], "approved")
        self.assertIsNone(states["budget_state"])
        self.assertEqual(self.gate.budgets.snapshot(month=MONTH)
                         ["global_used_usd"], "0.000000")

    def test_parallel_requests_exactly_one_authorized(self):
        self.budgets()
        self.approve()
        def invoke(_):
            try:
                return self.claim()["allowed"]
            except PermissionError:
                return False
        with ThreadPoolExecutor(max_workers=8) as executor:
            decisions = list(executor.map(invoke, range(8)))
        self.assertEqual(decisions.count(True), 1)
        self.assertEqual(decisions.count(False), 7)
        self.assertEqual(self.gate.budgets.snapshot(month=MONTH)
                         ["global_used_usd"], "0.015000")

    def test_parallel_cross_clinic_requests_never_exceed_global_cap(self):
        self.budgets(project="0.025000", clinic_a="0.020000",
                     clinic_b="0.020000")
        self.approve(clinic=A,operation=ONE,amount="0.020000")
        self.approve(clinic=B,operation=TWO,amount="0.020000")
        def invoke(x):
            try:
                return self.claim(clinic=x[0],operation=x[1],
                                  estimate="0.020000")["allowed"]
            except PermissionError:
                return False
        with ThreadPoolExecutor(max_workers=2) as executor:
            answers = list(executor.map(invoke,[(A,ONE),(B,TWO)]))
        self.assertEqual(answers.count(True),1)
        self.assertEqual(self.gate.budgets.snapshot(month=MONTH)
                         ["global_used_usd"], "0.020000")

    def test_wrong_month_rejected_and_no_approval_consumed(self):
        self.budgets()
        self.approve()
        with self.assertRaises(ValueError):
            self.claim(month="2026-11")
        self.assertEqual(self.gate.inspect_mock(clinic_id=A,operation_id=ONE)
                         ["approval_state"], "approved")

    def test_sao_paulo_calendar_month_at_utc_boundary(self):
        # This instant is Nov 1 UTC but still Oct 31 in São Paulo.
        near_midnight = datetime(2026, 11, 1, 1, 0, tzinfo=timezone.utc)
        self.budgets()
        self.approve(expiry=NOW+timedelta(minutes=30))
        with self.assertRaises(PermissionError):
            self.claim(now=near_midnight)  # The owner grant has expired.
        self.assertEqual(self.gate.inspect_mock(clinic_id=A,operation_id=ONE)
                         ["approval_state"], "approved")

    def test_rejected_owner_flag_cannot_create_approval(self):
        self.budgets()
        with self.assertRaises(PermissionError):
            self.approve(owner=False)
        with self.assertRaises(PermissionError):
            self.claim()

    def test_invalid_values_and_naive_time_rejected_without_side_effect(self):
        self.budgets()
        self.approve()
        for kw in ({"clinic":""}, {"operation":"plain-patient-phone"},
                   {"estimate":"NaN"}, {"estimate":True},
                   {"purpose":"clinical_diagnosis"},
                   {"model":"space separated model"},
                   {"now":NOW.replace(tzinfo=None)}):
            with self.subTest(kw=kw), self.assertRaises(
                    (ValueError,PermissionError)):
                self.claim(**kw)
        self.assertEqual(self.gate.budgets.snapshot(month=MONTH)
                         ["global_used_usd"], "0.000000")

    def test_no_patient_text_credentials_or_api_access_stored(self):
        self.budgets()
        self.approve()
        self.claim()
        raw = self.path.read_bytes()
        for forbidden in (b"patient_name", b"patient_phone",
                          b"medical_history", b"access_token",
                          b"refresh_token", b"api_key", b"Bearer "):
            self.assertNotIn(forbidden, raw)
        with sqlite3.connect(self.path) as db:
            tables = [r[0] for r in db.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")]
        self.assertEqual(len(tables),4)


if __name__=="__main__":
    unittest.main()
