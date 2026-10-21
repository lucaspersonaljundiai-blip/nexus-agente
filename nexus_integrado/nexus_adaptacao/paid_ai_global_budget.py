"""OFFLINE NEXUS AI credit budget across clinics: fail-closed and immutable.

The client is billed by clinic/patient, NEVER by token or message. These USD
budgets model internal provider exposure only. This module does not call the
Anthropic API, authenticate the owner, or modify live balances. It is not a
production payment or provider reconciliation module.

Production must atomically bind a trusted owner-approved operation from
paid_ai_call_approval to a provider request, with real receipts/identity, a
shared transactional store, and vendor balance alerts. No request may proceed
merely because this local budget has capacity.
"""
from __future__ import annotations

from contextlib import closing, contextmanager
from decimal import Decimal, InvalidOperation
from pathlib import Path
import re
import sqlite3

_CLINIC = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}\Z")
_MONTH = re.compile(r"20[0-9]{2}-(0[1-9]|1[0-2])\Z")
_OPERATION = re.compile(r"ai-[0-9a-f]{32}\Z")
_SCALE = Decimal("1000000")
_MAX_USD = Decimal("100000")


def _validate_id(value: object, pattern: re.Pattern, label: str) -> str:
    if type(value) is not str or pattern.fullmatch(value) is None:
        raise ValueError(label + " inválido")
    return value


def _micros(value: object) -> int:
    if isinstance(value, bool):
        raise ValueError("Valor financeiro inválido")
    try:
        n = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise ValueError("Valor financeiro inválido") from exc
    x = n * _SCALE
    if (not n.is_finite() or n <= 0 or n > _MAX_USD
            or x != x.to_integral_value()):
        raise ValueError("Orçamento USD deve ser positivo, exato e até 6 decimais")
    return int(x)


def _usd(micros: int) -> str:
    return format(Decimal(micros) / _SCALE, ".6f")


class OfflineAIBudget:
    """Shared project & clinic monthly caps, no external paid operation."""

    def __init__(self, db_path: str | Path):
        self.path = Path(db_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS ai_project_months (
                    month TEXT PRIMARY KEY,
                    cap_micros INTEGER NOT NULL CHECK(cap_micros>0)
                );
                CREATE TABLE IF NOT EXISTS ai_clinic_months (
                    month TEXT NOT NULL,
                    clinic_id TEXT NOT NULL,
                    cap_micros INTEGER NOT NULL CHECK(cap_micros>0),
                    PRIMARY KEY(month,clinic_id),
                    FOREIGN KEY(month) REFERENCES ai_project_months(month)
                );
                CREATE TABLE IF NOT EXISTS ai_project_intents (
                    clinic_id TEXT NOT NULL,
                    operation_id TEXT NOT NULL,
                    month TEXT NOT NULL,
                    reserved_micros INTEGER NOT NULL CHECK(reserved_micros>0),
                    actual_micros INTEGER,
                    state TEXT NOT NULL CHECK(state IN
                        ('reserved','review_required','settled','released')),
                    PRIMARY KEY(clinic_id,operation_id),
                    FOREIGN KEY(month,clinic_id)
                        REFERENCES ai_clinic_months(month,clinic_id)
                );
                CREATE INDEX IF NOT EXISTS idx_ai_budget_month
                    ON ai_project_intents(month, clinic_id, state);
            """)

    @contextmanager
    def _db(self):
        with closing(sqlite3.connect(str(self.path), timeout=15,
                                     isolation_level=None)) as db:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("PRAGMA busy_timeout=15000")
            yield db

    @contextmanager
    def _write(self):
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                yield db
                db.execute("COMMIT")
            except BaseException:
                db.execute("ROLLBACK")
                raise

    @staticmethod
    def _used(db, *, month: str, clinic_id: str | None = None) -> int:
        sql = """SELECT COALESCE(SUM(CASE
                     WHEN state='settled' THEN actual_micros
                     WHEN state IN ('reserved','review_required')
                          THEN reserved_micros ELSE 0 END),0)
                 FROM ai_project_intents WHERE month=?"""
        params = [month]
        if clinic_id is not None:
            sql += " AND clinic_id=?"
            params.append(clinic_id)
        return db.execute(sql, params).fetchone()[0]

    def configure_month(self, *, month: str, project_cap_usd: object) -> dict:
        period = _validate_id(month, _MONTH, "Mês")
        cap = _micros(project_cap_usd)
        with self._write() as db:
            row = db.execute("""SELECT cap_micros FROM ai_project_months
                                WHERE month=?""", (period,)).fetchone()
            if row is None:
                db.execute("INSERT INTO ai_project_months VALUES (?, ?)", (period,cap))
            elif row[0] != cap:
                raise ValueError("Teto global mensal é imutável")
        return {"month":period, "cap_usd":_usd(cap), "simulation_only":True}

    def configure_clinic(self, *, month: str, clinic_id: str,
                         clinic_cap_usd: object) -> dict:
        period = _validate_id(month, _MONTH, "Mês")
        clinic = _validate_id(clinic_id, _CLINIC, "Clínica")
        cap = _micros(clinic_cap_usd)
        with self._write() as db:
            global_row = db.execute("""SELECT cap_micros FROM ai_project_months
                                     WHERE month=?""", (period,)).fetchone()
            if global_row is None:
                raise PermissionError("Teto global não definido")
            if cap > global_row[0]:
                raise ValueError("Teto da clínica excede o teto global")
            row = db.execute("""SELECT cap_micros FROM ai_clinic_months
                                WHERE month=? AND clinic_id=?""",
                             (period, clinic)).fetchone()
            if row is None:
                db.execute("INSERT INTO ai_clinic_months VALUES (?,?,?)",
                           (period,clinic,cap))
            elif row[0] != cap:
                raise ValueError("Teto da clínica é imutável")
        return {"clinic_id":clinic, "month":period, "cap_usd":_usd(cap),
                "simulation_only":True}

    def reserve_mock(self, *, month: str, clinic_id: str, operation_id: str,
                     estimated_max_usd: object) -> dict:
        """Hold money under BOTH caps; no provider request is made.

        The caller needs separate owner authorization, identity checks, and
        one-time paid_ai_call_approval claim before any REAL API call.
        """
        period = _validate_id(month, _MONTH, "Mês")
        clinic = _validate_id(clinic_id, _CLINIC, "Clínica")
        operation = _validate_id(operation_id, _OPERATION, "Operação")
        estimate = _micros(estimated_max_usd)
        with self._write() as db:
            prior = db.execute("""SELECT month,reserved_micros,state
                FROM ai_project_intents WHERE clinic_id=? AND operation_id=?""",
                               (clinic,operation)).fetchone()
            if prior is not None:
                if prior[0] != period or prior[1] != estimate:
                    raise ValueError("Operação reaproveitada com parâmetros diferentes")
                return {"allowed":False, "state":prior[2],
                        "replay_blocked":True, "provider_calls_made":0,
                        "simulation_only":True}
            global_cap = db.execute("""SELECT cap_micros FROM ai_project_months
                WHERE month=?""", (period,)).fetchone()
            clinic_cap = db.execute("""SELECT cap_micros FROM ai_clinic_months
                WHERE month=? AND clinic_id=?""", (period,clinic)).fetchone()
            if global_cap is None or clinic_cap is None:
                raise PermissionError("Orçamento não configurado; negar uso")
            global_used = self._used(db,month=period)
            clinic_used = self._used(db,month=period,clinic_id=clinic)
            if global_used + estimate > global_cap[0]:
                return {"allowed":False, "state":"global_limit",
                        "global_remaining_usd":_usd(max(0,global_cap[0]-global_used)),
                        "replay_blocked":False, "provider_calls_made":0,
                        "simulation_only":True}
            if clinic_used + estimate > clinic_cap[0]:
                return {"allowed":False, "state":"clinic_limit",
                        "clinic_remaining_usd":_usd(max(0,clinic_cap[0]-clinic_used)),
                        "replay_blocked":False, "provider_calls_made":0,
                        "simulation_only":True}
            db.execute("""INSERT INTO ai_project_intents
                VALUES (?,?,?,?,NULL,'reserved')""",
                       (clinic,operation,period,estimate))
            return {
                "allowed":True, "state":"reserved",
                "global_remaining_usd":_usd(global_cap[0]-global_used-estimate),
                "clinic_remaining_usd":_usd(clinic_cap[0]-clinic_used-estimate),
                "provider_calls_made":0, "simulation_only":True,
            }

    def hold_uncertain_mock(self, *, clinic_id: str, operation_id: str) -> dict:
        clinic = _validate_id(clinic_id, _CLINIC, "Clínica")
        operation = _validate_id(operation_id, _OPERATION, "Operação")
        with self._write() as db:
            existing = db.execute("""SELECT state FROM ai_project_intents
                WHERE clinic_id=? AND operation_id=?""",
                                  (clinic,operation)).fetchone()
            if existing is None:
                raise LookupError("Operação desconhecida")
            if existing[0] == "reserved":
                db.execute("""UPDATE ai_project_intents SET state='review_required'
                    WHERE clinic_id=? AND operation_id=?""", (clinic,operation))
                state = "review_required"
            else:
                state = existing[0]
        return {"state":state, "provider_calls_made":0,
                "simulation_only":True}

    def release_mock(self, *, clinic_id: str, operation_id: str,
                     confirmed_no_provider_call: bool) -> dict:
        if confirmed_no_provider_call is not True:
            raise PermissionError("Sem prova de operação não realizada")
        clinic = _validate_id(clinic_id, _CLINIC, "Clínica")
        operation = _validate_id(operation_id, _OPERATION, "Operação")
        with self._write() as db:
            existing = db.execute("""SELECT state FROM ai_project_intents
                WHERE clinic_id=? AND operation_id=?""",
                                  (clinic,operation)).fetchone()
            if existing is None:
                raise LookupError("Operação desconhecida")
            if existing[0] == "released":
                state = "released"
            elif existing[0] == "reserved":
                db.execute("""UPDATE ai_project_intents SET state='released'
                    WHERE clinic_id=? AND operation_id=?""",
                           (clinic,operation))
                state = "released"
            else:
                raise PermissionError("Revisão ou liquidação bloqueiam liberação")
        return {"state":state, "provider_calls_made":0,
                "simulation_only":True}

    def settle_mock(self, *, clinic_id: str, operation_id: str,
                    observed_usd: object, receipt_authenticated_upstream: bool) -> dict:
        """Model provider overrun with a TRUSTED mock receipt, not real billing.

        No authentication is performed here. This function must not be wired
        to network requests or use an untrusted boolean in production.
        """
        if receipt_authenticated_upstream is not True:
            raise PermissionError("Recibo fictício não atestado")
        clinic = _validate_id(clinic_id, _CLINIC, "Clínica")
        operation = _validate_id(operation_id, _OPERATION, "Operação")
        actual = _micros(observed_usd)
        with self._write() as db:
            row = db.execute("""SELECT month,reserved_micros,actual_micros,state
                FROM ai_project_intents WHERE clinic_id=? AND operation_id=?""",
                             (clinic,operation)).fetchone()
            if row is None:
                raise LookupError("Operação desconhecida")
            period, estimate, old_actual, state = row
            if state == "settled":
                if old_actual != actual:
                    raise ValueError("Recibo conflitante")
                duplicate = True
            elif state in ("reserved","review_required"):
                db.execute("""UPDATE ai_project_intents
                    SET state='settled',actual_micros=?
                    WHERE clinic_id=? AND operation_id=?""",
                           (actual,clinic,operation))
                duplicate = False
            else:
                raise PermissionError("Reserva liberada não pode ser liquidada")
            global_used = self._used(db,month=period)
            clinic_used = self._used(db,month=period,clinic_id=clinic)
            global_cap = db.execute("""SELECT cap_micros FROM ai_project_months
                WHERE month=?""", (period,)).fetchone()[0]
            clinic_cap = db.execute("""SELECT cap_micros FROM ai_clinic_months
                WHERE month=? AND clinic_id=?""", (period,clinic)).fetchone()[0]
            return {
                "state":"settled", "idempotent":duplicate,
                "over_estimate": actual > estimate,
                "global_over_cap":global_used > global_cap,
                "clinic_over_cap":clinic_used > clinic_cap,
                "manual_review_required": global_used > global_cap or
                                          clinic_used > clinic_cap,
                "provider_calls_made":0, "simulation_only":True,
            }

    def snapshot(self, *, month: str, clinic_id: str | None = None) -> dict:
        period = _validate_id(month, _MONTH, "Mês")
        if clinic_id is not None:
            clinic_id = _validate_id(clinic_id, _CLINIC, "Clínica")
        with self._db() as db:
            cap = db.execute("""SELECT cap_micros FROM ai_project_months
                WHERE month=?""", (period,)).fetchone()
            if cap is None:
                raise LookupError("Mês não configurado")
            global_used = self._used(db,month=period)
            result = {"month":period, "global_cap_usd":_usd(cap[0]),
                      "global_used_usd":_usd(global_used),
                      "global_remaining_usd":_usd(max(0,cap[0]-global_used)),
                      "global_over_cap":global_used > cap[0],
                      "provider_calls_made":0,"patient_data_stored":False,
                      "simulation_only":True}
            if clinic_id is not None:
                row = db.execute("""SELECT cap_micros FROM ai_clinic_months
                    WHERE month=? AND clinic_id=?""", (period,clinic_id)).fetchone()
                if row is None:
                    raise LookupError("Clínica sem orçamento")
                used = self._used(db,month=period,clinic_id=clinic_id)
                result.update({"clinic_id":clinic_id,
                               "clinic_cap_usd":_usd(row[0]),
                               "clinic_used_usd":_usd(used),
                               "clinic_remaining_usd":_usd(max(0,row[0]-used)),
                               "clinic_over_cap":used > row[0]})
        return result
