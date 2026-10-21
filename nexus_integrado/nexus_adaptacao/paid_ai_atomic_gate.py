"""Single-transaction OFFLINE NEXUS Anthropic approval + budget gate.

This is a local SQLite contract built on the existing paid_ai_approvals and
ai_project_months/ai_clinic_months/ai_project_intents schemas. Unlike calling
PaidAICallApproval.claim() then OfflineAIBudget.reserve_mock() separately,
both transitions happen inside ONE BEGIN IMMEDIATE and commit or roll back
together. No provider SDK, credentials, network, payload, patient data or calls.

IMPORTANT: even an allowed sandbox result never authorizes a REAL paid API
request. Real use requires owner identity/MFA, central encrypted transactional
storage, authenticated provider reconciliation and a separate reviewed adapter.
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from .paid_ai_call_approval import (
    PaidAICallApproval, _id, _time, _micro_usd,
    _CLINIC_ID, _OPERATION_ID, _MODEL_ID, _PURPOSE_CODES, _PROVIDER,
)
from .paid_ai_global_budget import (
    OfflineAIBudget, _MONTH, _validate_id, _usd,
)

_BUSINESS_ZONE = ZoneInfo("America/Sao_Paulo")


class OfflineAtomicAISpendGate:
    """One-db offline gate. Never deploy this as an API endpoint as-is."""

    def __init__(self, db_path: str | Path):
        self.path = Path(db_path)
        # Both existing components MUST share one SQLite file. Their public
        # methods can configure budgets and record separate owner approval.
        self.approvals = PaidAICallApproval(self.path)
        self.budgets = OfflineAIBudget(self.path)

    def claim_approved_budget(self, *, month: str, clinic_id: str,
                              operation_id: str, provider: str,
                              purpose_code: str, model_id: str,
                              estimated_max_cost_usd: object,
                              now: datetime) -> dict:
        """Atomically claim prior consent and reserve BOTH monthly budgets.

        This only simulates a future pre-send step. A denied budget DOES NOT
        consume an owner's existing approval. After claiming, even a failed
        or ambiguous provider outcome must not reuse the operation. All
        trusted identity attestations happen upstream of approval storage.
        """
        clinic = _id(clinic_id, _CLINIC_ID, "Clínica")
        operation = _id(operation_id, _OPERATION_ID, "Operação")
        period = _validate_id(month, _MONTH, "Mês")
        instant = _time(now)
        # Clinic-facing billing periods are aligned with São Paulo calendar
        # time, not arbitrary caller-supplied months or midnight UTC.
        if instant.astimezone(_BUSINESS_ZONE).strftime("%Y-%m") != period:
            raise ValueError("Mês não coincide com a data operacional")
        if provider != _PROVIDER:
            raise PermissionError("Provedor não aprovado")
        if type(purpose_code) is not str or purpose_code not in _PURPOSE_CODES:
            raise PermissionError("Finalidade não aprovada")
        model = _id(model_id, _MODEL_ID, "Modelo")
        estimate = _micro_usd(estimated_max_cost_usd)

        # Using the budget's transaction primitive (rather than separate
        # public methods) is deliberate: auth UPDATE and reservation INSERT
        # share this connection, lock, commit and rollback.
        with self.budgets._write() as db:
            approval = db.execute("""
                SELECT provider, purpose_code, model_id,
                       max_micro_usd, expires_at, state
                FROM paid_ai_approvals
                WHERE clinic_id=? AND operation_id=?
            """, (clinic, operation)).fetchone()
            if approval is None:
                raise PermissionError("Nenhuma autorização explícita prévia")
            p, purpose, approved_model, cap, deadline, state = approval
            if (state != "approved" or p != provider or purpose != purpose_code
                    or approved_model != model
                    or instant >= datetime.fromisoformat(deadline)
                    or estimate > cap):
                raise PermissionError("Autorização vencida, usada ou incompatível")

            # Protect against legacy manual reservations and duplicated IDs.
            previous = db.execute("""
                SELECT 1 FROM ai_project_intents
                WHERE clinic_id=? AND operation_id=?
            """, (clinic, operation)).fetchone()
            if previous:
                raise PermissionError("Operação já reservada anteriormente")

            month_row = db.execute("""
                SELECT cap_micros FROM ai_project_months WHERE month=?
            """, (period,)).fetchone()
            clinic_row = db.execute("""
                SELECT cap_micros FROM ai_clinic_months
                WHERE month=? AND clinic_id=?
            """, (period, clinic)).fetchone()
            if month_row is None or clinic_row is None:
                raise PermissionError("Orçamentos mensal e da clínica não configurados")

            global_used = self.budgets._used(db, month=period)
            clinic_used = self.budgets._used(
                db, month=period, clinic_id=clinic)
            if global_used + estimate > month_row[0]:
                return {
                    "allowed": False, "reason": "global_limit",
                    "owner_approval_preserved": True,
                    "provider_calls_made": 0, "simulation_only": True,
                }
            if clinic_used + estimate > clinic_row[0]:
                return {
                    "allowed": False, "reason": "clinic_limit",
                    "owner_approval_preserved": True,
                    "provider_calls_made": 0, "simulation_only": True,
                }

            updated = db.execute("""
                UPDATE paid_ai_approvals SET state='claimed'
                WHERE clinic_id=? AND operation_id=? AND state='approved'
            """, (clinic, operation))
            if updated.rowcount != 1:
                raise PermissionError("Aprovação alterada durante a transação")
            db.execute("""
                INSERT INTO ai_project_intents
                (clinic_id,operation_id,month,reserved_micros,
                 actual_micros,state)
                VALUES (?,?,?,?,NULL,'reserved')
            """, (clinic, operation, period, estimate))

            return {
                "allowed": True, "owner_approval_claimed": True,
                "both_budgets_reserved": True,
                "global_remaining_usd": _usd(
                    month_row[0] - global_used - estimate),
                "clinic_remaining_usd": _usd(
                    clinic_row[0] - clinic_used - estimate),
                "estimated_max_cost_usd": _usd(estimate),
                "provider_calls_made": 0,
                "simulation_only": True,
                "production_approved": False,
            }

    def inspect_mock(self, *, clinic_id: str, operation_id: str) -> dict:
        """Read states without exporting clinician/patient content."""
        clinic = _id(clinic_id, _CLINIC_ID, "Clínica")
        operation = _id(operation_id, _OPERATION_ID, "Operação")
        with self.budgets._db() as db:
            approval = db.execute("""
                SELECT state FROM paid_ai_approvals
                WHERE clinic_id=? AND operation_id=?
            """, (clinic, operation)).fetchone()
            intent = db.execute("""
                SELECT state FROM ai_project_intents
                WHERE clinic_id=? AND operation_id=?
            """, (clinic, operation)).fetchone()
        return {
            "approval_state": approval[0] if approval else None,
            "budget_state": intent[0] if intent else None,
            "provider_calls_made": 0,
            "simulation_only": True,
        }
