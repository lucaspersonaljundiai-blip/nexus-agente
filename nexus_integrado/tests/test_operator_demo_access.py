"""Offline operator policy and emergency pause adversarial tests.

The signed grant is a fake backend assertion, NOT authentication of a real
professional. No third-party service, patient or clinic data is accessed.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import tempfile
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from nexus_adaptacao.aggregate_metrics import PeriodTotals
from nexus_adaptacao.availability_contract import CalendarSlot, CalendarView
from nexus_adaptacao.billing import ClinicPlan
from nexus_adaptacao.calendar_source_gate import CalendarSource
from nexus_adaptacao.clinic_economics import plan_operating_budget
from nexus_adaptacao.lead_pipeline import B2BLead
from nexus_adaptacao.lead_qualification import ClinicProfile
from nexus_adaptacao.operator_demo_access import (
    issue_mock_operator_grant, verify_mock_operator_grant,
    OfflineDemoPauseRegistry, guarded_fictional_preflight,
)

NOW = datetime(2026, 10, 21, 13, tzinfo=timezone.utc)
CLINIC = "clinica_demo_ficticia"
OTHER = "clinica_demo_outra"
KEY = b"this-secret-is-fictitious-for-offline-tests-only-123456789"
WRONG = b"distinct-fictitious-key-for-testing-only-123456789"
PLAN = ClinicPlan("essencial", Decimal("697.00"), 300, Decimal("2.50"))
PLANS = {"essencial": PLAN}


def assumptions():
    return {
        "provider_per_message_brl": ".01",
        "ai_per_patient_brl": ".05",
        "infra_brl": "10",
        "support_brl": "25",
        "tax_rate": ".1",
        "monthly_variable_cost_cap_brl": "100",
    }


def fictitious_preflight(*, clinic=CLINIC):
    return dict(
        clinic_id=clinic,
        view=CalendarView(clinic, NOW, (CalendarSlot(
            "slot1", "professional1", NOW + timedelta(hours=2),
            NOW + timedelta(hours=3)),)),
        source=CalendarSource(clinic, "cal1", "offline_mock", "rev1", True, NOW),
        allowed_calendar_ids=("cal1",),
        profile=ClinicProfile("fisioterapia", 250, 3, True, True, True, True),
        lead=B2BLead("b2b_fictional", stage="diagnosis_completed",
                     business_contact_permission=True,
                     diagnosed_problem=True, readiness_for_pilot=True),
        agenda_totals=PeriodTotals(100, 60, 10, 5, 20, 10, 6, 4, 2),
        budget=plan_operating_budget(plan=PLAN, expected_patients=150,
                                     expected_messages_per_patient="5",
                                     **assumptions()),
        plans=PLANS, cost_assumptions=assumptions(),
        average_messages_per_patient="5", stressed_messages_per_patient="40",
        now=NOW,
    )


def grant(*, clinic=CLINIC, role="owner", action="review_demo",
          issued_at=NOW, lifetime_seconds=300, secret=KEY):
    return issue_mock_operator_grant(clinic_id=clinic, role=role, action=action,
                                     issued_at=issued_at, lifetime_seconds=lifetime_seconds,
                                     secret=secret)


class OperatorPolicyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "policy.sqlite3"
        self.reg = OfflineDemoPauseRegistry(self.path)

    def tearDown(self):
        self.temp.cleanup()

    def resume(self, *, clinic=CLINIC):
        return self.reg.change_pause(clinic_id=clinic, paused=False,
                                     grant=grant(clinic=clinic,action="manage_pause"),
                                     now=NOW, secret=KEY)

    def pause(self, *, clinic=CLINIC):
        return self.reg.change_pause(clinic_id=clinic, paused=True,
                                     grant=grant(clinic=clinic,action="manage_pause"),
                                     now=NOW, secret=KEY)

    def run_demo(self, *, clinic=CLINIC, token=None, **kwargs):
        params = fictitious_preflight(clinic=clinic)
        params.update(kwargs)
        return guarded_fictional_preflight(
            operator_grant=token if token is not None else grant(clinic=clinic),
            registry=self.reg, grant_secret=KEY, **params)

    def test_unregistered_clinic_closed_by_default(self):
        with self.assertRaises(PermissionError):
            self.run_demo()

    def test_authorized_resume_then_demo_only(self):
        self.resume()
        result = self.run_demo()
        self.assertTrue(result["fictional_demo_may_be_presented_for_human_review"])
        self.assertFalse(result["real_pilot_authorized"])
        self.assertFalse(result["security_screen"]["operator_identity_verified"])
        self.assertEqual(result["technical_production_gates_passed"], 0)
        self.assertFalse(result["operator_access"]["login_or_identity_provider_verified_here"])
        self.assertEqual(result["provider_actions"], 0)

    def test_emergency_pause_blocks_review(self):
        self.resume()
        self.pause()
        with self.assertRaises(PermissionError):
            self.run_demo()

    def test_pause_survives_restart(self):
        self.resume()
        self.pause()
        self.reg = OfflineDemoPauseRegistry(self.path)
        with self.assertRaises(PermissionError):
            self.run_demo()

    def test_active_state_survives_restart(self):
        self.resume()
        self.reg = OfflineDemoPauseRegistry(self.path)
        self.assertFalse(self.run_demo()["real_pilot_authorized"])

    def test_clinic_isolation_paused_tenant(self):
        self.resume()
        with self.assertRaises(PermissionError):
            self.run_demo(clinic=OTHER)
        self.assertFalse(self.run_demo()["real_pilot_authorized"])

    def test_clinic_isolation_two_independent_pauses(self):
        self.resume()
        self.resume(clinic=OTHER)
        self.pause()
        with self.assertRaises(PermissionError):
            self.run_demo()
        self.assertFalse(self.run_demo(clinic=OTHER)["real_pilot_authorized"])

    def test_wrong_clinic_grant_denied(self):
        self.resume()
        with self.assertRaises(PermissionError):
            self.run_demo(token=grant(clinic=OTHER))

    def test_reception_role_denied_at_issuance(self):
        with self.assertRaises(PermissionError):
            grant(role="reception")

    def test_professional_role_denied_at_issuance(self):
        with self.assertRaises(PermissionError):
            grant(role="professional")

    def test_manager_allowed_readonly_review(self):
        self.resume()
        result = self.run_demo(token=grant(role="manager"))
        self.assertEqual(result["operator_access"]["role"], "manager")
        self.assertFalse(result["real_pilot_authorized"])

    def test_manager_cannot_manage_pause(self):
        with self.assertRaises(PermissionError):
            grant(role="manager", action="manage_pause")

    def test_review_grant_cannot_manage_pause(self):
        with self.assertRaises(PermissionError):
            self.reg.change_pause(
                clinic_id=CLINIC, paused=False, grant=grant(action="review_demo"),
                now=NOW, secret=KEY)

    def test_manage_pause_grant_cannot_review(self):
        self.resume()
        with self.assertRaises(PermissionError):
            self.run_demo(token=grant(action="manage_pause"))

    def test_expired_grant_denied(self):
        self.resume()
        with self.assertRaises(PermissionError):
            self.reg.require_active(clinic_id=CLINIC, grant=grant(),
                                    now=NOW + timedelta(minutes=6), secret=KEY)

    def test_future_grant_denied(self):
        self.resume()
        with self.assertRaises(PermissionError):
            self.reg.require_active(clinic_id=CLINIC,
                grant=grant(issued_at=NOW + timedelta(minutes=1)),
                now=NOW, secret=KEY)

    def test_tampered_grant_denied(self):
        self.resume()
        token = grant()
        token = token[:-1] + ("0" if token[-1] != "0" else "1")
        with self.assertRaises(PermissionError):
            self.run_demo(token=token)

    def test_wrong_secret_denied(self):
        self.resume()
        with self.assertRaises(PermissionError):
            verify_mock_operator_grant(grant(), clinic_id=CLINIC,
                action="review_demo", now=NOW, secret=WRONG)

    def test_short_key_denied(self):
        with self.assertRaises(ValueError):
            grant(secret=b"short")

    def test_boolean_duration_denied(self):
        with self.assertRaises(ValueError):
            grant(lifetime_seconds=True)

    def test_boolean_pause_denied(self):
        with self.assertRaises(ValueError):
            self.reg.change_pause(clinic_id=CLINIC, paused=1,
                                  grant=grant(action="manage_pause"),
                                  now=NOW, secret=KEY)

    def test_pause_cannot_be_changed_without_owner_grant(self):
        with self.assertRaises(ValueError):
            self.reg.change_pause(clinic_id=CLINIC, paused=False,
                                  grant="", now=NOW, secret=KEY)
        with self.assertRaises(PermissionError):
            self.run_demo()

    def test_invalid_session_action_denied(self):
        with self.assertRaises(PermissionError):
            grant(action="invoice_patient")

    def test_token_has_no_plaintext_secret(self):
        token=grant()
        self.assertNotIn(KEY.decode(), token)

    def test_pause_database_has_no_tokens_or_clinical_fields(self):
        self.resume()
        self.pause()
        contents=self.path.read_bytes()
        self.assertNotIn(KEY,contents)
        self.assertNotIn(b"motivo_consulta",contents)
        self.assertNotIn(b"quais_exames",contents)

    def test_concurrent_pause_write_not_corrupt_database(self):
        self.resume()
        def task(i):
            return self.reg.change_pause(
                clinic_id=CLINIC, paused=bool(i % 2),
                grant=grant(action="manage_pause"), now=NOW, secret=KEY)
        with ThreadPoolExecutor(max_workers=5) as pool:
            rows=list(pool.map(task,range(12)))
        self.assertEqual(len(rows),12)
        # The final state may vary by execution order, but it is always a valid
        # Boolean; pause then verify blocks, independent of concurrent ordering.
        self.pause()
        with self.assertRaises(PermissionError):
            self.run_demo()

    def test_source_claimed_google_does_not_bypass_pause(self):
        with self.assertRaises(PermissionError):
            self.run_demo(source=CalendarSource(
                CLINIC,"cal1","google","rev1",True,NOW))

    def test_financial_review_still_blocks_mock_offer(self):
        self.resume()
        costs=assumptions()
        costs["provider_per_message_brl"]="10"
        result=self.run_demo(cost_assumptions=costs)
        self.assertIn("financial_review_required",result["mock_demo_blockers"])
        self.assertFalse(result["fictional_demo_may_be_presented_for_human_review"])

    def test_commercial_consent_still_required(self):
        self.resume()
        lead=B2BLead("lead", stage="diagnosis_completed",
                     business_contact_permission=False,
                     diagnosed_problem=True,readiness_for_pilot=True)
        result=self.run_demo(lead=lead)
        self.assertIn("business_contact_not_permitted",result["mock_demo_blockers"])

    def test_non_registry_rejected(self):
        with self.assertRaises(TypeError):
            guarded_fictional_preflight(operator_grant=grant(),
                registry=None,grant_secret=KEY,**fictitious_preflight())

    def test_invalid_operator_clinic_identifier_rejected(self):
        with self.assertRaises(ValueError):
            grant(clinic="invalid clinic")

    def test_revoke_already_paused_is_idempotent(self):
        self.pause()
        self.pause()
        with self.assertRaises(PermissionError):
            self.run_demo()


if __name__ == "__main__":
    unittest.main()
