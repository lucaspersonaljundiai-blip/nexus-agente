"""Offline fail-closed approval barrier for future *paid* NEXUS AI calls.

No provider SDK, network transport, API key, or patient data. A trusted backend
must authenticate the project owner and call approve() only AFTER showing the
estimated maximum and getting explicit per-operation consent. The boolean below
is an attestation from that trusted backend, NOT standalone authentication.

This is an offline contract, not production authorization. Do not expose this
class as an HTTP route or use it as the sole spending control. A production
adapter also needs robust owner identity, provider reconciliation, central
budgeting, signed audit events, and secret management.
"""
from __future__ import annotations

from contextlib import closing, contextmanager
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path
import re
import sqlite3


_CLINIC_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,79}\Z")
_OPERATION_ID = re.compile(r"ai-[0-9a-f]{32}\Z")
_PROVIDER = "anthropic"
_PURPOSE_CODES = frozenset(("administrative_faq", "interpret_scheduling", "draft_admin_reply"))
_MODEL_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,79}\Z")
_FACTOR = Decimal("1000000")
_MAX_SINGLE_CALL_USD = Decimal("5")


def _id(value: object, regex: re.Pattern, label: str) -> str:
    if not isinstance(value, str) or regex.fullmatch(value) is None:
        raise ValueError(label + " inválido")
    return value


def _micro_usd(value: object) -> int:
    if isinstance(value, bool):
        raise ValueError("Valor monetário inválido")
    try:
        number = Decimal(str(value))
    except (TypeError, ValueError, InvalidOperation) as exc:
        raise ValueError("Valor monetário inválido") from exc
    scaled = number * _FACTOR
    if (not number.is_finite() or number <= 0 or
            number > _MAX_SINGLE_CALL_USD or scaled != scaled.to_integral_value()):
        raise ValueError("Limite deve ser USD positivo e exato (6 decimais)")
    return int(scaled)


def _time(value: datetime) -> datetime:
    if (not isinstance(value, datetime) or value.tzinfo is None or
            value.utcoffset() is None):
        raise ValueError("Horário com fuso obrigatório")
    return value


class PaidAICallApproval:
    """Durable simulation of per-operation owner approval; default is DENY.

    A claim can succeed ONCE only. Unknown provider outcome stays claimed, never
    silently released/retried. No message, invoice, model call, or patient data is
    created here. SQLite is an offline fixture, not hardened production storage.
    """

    def __init__(self, db_path: str | Path):
        self.path = Path(db_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connection() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS paid_ai_approvals (
                    clinic_id TEXT NOT NULL,
                    operation_id TEXT NOT NULL,
                    provider TEXT NOT NULL CHECK(provider='anthropic'),
                    purpose_code TEXT NOT NULL,
                    model_id TEXT NOT NULL,
                    max_micro_usd INTEGER NOT NULL CHECK(max_micro_usd > 0),
                    expires_at TEXT NOT NULL,
                    state TEXT NOT NULL CHECK(state IN ('approved','claimed','revoked')),
                    PRIMARY KEY(clinic_id, operation_id)
                );
            """)

    @contextmanager
    def _connection(self):
        with closing(sqlite3.connect(
                str(self.path), timeout=10, isolation_level=None)) as db:
            db.execute("PRAGMA busy_timeout=10000")
            yield db

    @contextmanager
    def _write(self):
        with self._connection() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                yield db
                db.execute("COMMIT")
            except BaseException:
                db.execute("ROLLBACK")
                raise

    def approve(self, *, clinic_id: str, operation_id: str,
                provider: str, purpose_code: str, model_id: str,
                max_cost_usd: object,
                now: datetime, expires_at: datetime,
                owner_explicitly_authorized_upstream: bool) -> dict:
        """Record one separate prior approval from a trusted owner flow.

        Never derive owner_explicitly_authorized_upstream from a client-provided
        form field, query, LLM output, or WhatsApp text.
        """
        if owner_explicitly_authorized_upstream is not True:
            raise PermissionError("Autorização explícita do dono obrigatória")
        clinic = _id(clinic_id, _CLINIC_ID, "Clínica")
        operation = _id(operation_id, _OPERATION_ID, "Operação")
        if provider != _PROVIDER:
            raise ValueError("Provedor não aprovado")
        if purpose_code not in _PURPOSE_CODES:
            raise ValueError("Finalidade não aprovada")
        model = _id(model_id, _MODEL_ID, "Modelo")
        cap = _micro_usd(max_cost_usd)
        now, expires_at = _time(now), _time(expires_at)
        if not now < expires_at <= now + timedelta(hours=24):
            raise ValueError("Autorização vencida ou prazo acima de 24 horas")
        with self._write() as db:
            try:
                db.execute("""
                    INSERT INTO paid_ai_approvals VALUES (?, ?, ?, ?, ?, ?, ?, 'approved')
                """, (clinic, operation, provider, purpose_code, model,
                      cap, expires_at.isoformat()))
            except sqlite3.IntegrityError as exc:
                raise ValueError("Uma aprovação não pode ser reutilizada") from exc
        return {"state": "approved", "max_cost_usd": str(Decimal(cap) / _FACTOR),
                "single_operation": True, "api_calls_made": 0,
                "simulation_only": True}

    def claim(self, *, clinic_id: str, operation_id: str, provider: str,
              purpose_code: str, model_id: str,
              estimated_max_cost_usd: object, now: datetime) -> dict:
        """Atomically consume exactly one grant BEFORE a future paid request.

        A failed or ambiguous external call must be reviewed/reconciled; no
        retry is allowed with this grant. Calling this method never calls AI.
        """
        clinic = _id(clinic_id, _CLINIC_ID, "Clínica")
        operation = _id(operation_id, _OPERATION_ID, "Operação")
        if provider != _PROVIDER:
            raise PermissionError("Provedor sem autorização")
        if purpose_code not in _PURPOSE_CODES:
            raise PermissionError("Finalidade sem autorização")
        model = _id(model_id, _MODEL_ID, "Modelo")
        estimate = _micro_usd(estimated_max_cost_usd)
        now = _time(now)
        with self._write() as db:
            row = db.execute("""
                SELECT provider, purpose_code, model_id, max_micro_usd, expires_at, state
                FROM paid_ai_approvals
                WHERE clinic_id=? AND operation_id=?
            """, (clinic, operation)).fetchone()
            if row is None:
                raise PermissionError("Sem autorização prévia para operação paga")
            permitted_provider, permitted_purpose, permitted_model, cap, deadline, state = row
            if (state != "approved" or permitted_provider != provider or
                    permitted_purpose != purpose_code or permitted_model != model or
                    now >= datetime.fromisoformat(deadline) or estimate > cap):
                raise PermissionError("Operação paga bloqueada por política")
            db.execute("""
                UPDATE paid_ai_approvals SET state='claimed'
                WHERE clinic_id=? AND operation_id=?
            """, (clinic, operation))
        return {"state": "claimed", "one_time_grant_consumed": True,
                "estimated_max_cost_usd": str(Decimal(estimate) / _FACTOR),
                "api_calls_made": 0, "simulation_only": True}

    def revoke(self, *, clinic_id: str, operation_id: str,
               owner_explicitly_authorized_upstream: bool) -> dict:
        if owner_explicitly_authorized_upstream is not True:
            raise PermissionError("Revogação só pelo dono autenticado")
        clinic = _id(clinic_id, _CLINIC_ID, "Clínica")
        operation = _id(operation_id, _OPERATION_ID, "Operação")
        with self._write() as db:
            row = db.execute("""SELECT state FROM paid_ai_approvals
                WHERE clinic_id=? AND operation_id=?""", (clinic, operation)).fetchone()
            if row is None:
                raise LookupError("Autorização inexistente")
            if row[0] == "claimed":
                raise PermissionError("Chamada incerta requer conciliação")
            db.execute("""UPDATE paid_ai_approvals SET state='revoked'
                WHERE clinic_id=? AND operation_id=?""", (clinic, operation))
        return {"state": "revoked", "api_calls_made": 0,
                "simulation_only": True}
