"""Fail-closed, durable *internal* cost reservations for an offline NEXUS clinic.

The commercial model remains one subscription per clinic, plus unique patients
served. This ledger never counts billable patients, sends messages, handles
provider tokens, records clinical text, or invoices anyone.

A future verified transport must reserve an estimate BEFORE any send, then use
an authenticated receipt to settle the observed cost. Unknown delivery outcomes
are quarantined rather than silently retried or released. A real system also
needs identity/authentication, hardened multi-worker storage and provider APIs.
"""
from __future__ import annotations

from contextlib import closing, contextmanager
from decimal import Decimal, InvalidOperation
from pathlib import Path
import re
import sqlite3

_CLINIC = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}\Z")
_OPERATION = re.compile(r"op-[0-9a-f]{32}\Z")
_MONTH = re.compile(r"\d{4}-(0[1-9]|1[0-2])\Z")
_SCALE = Decimal("1000000")


def _identifier(value: str, pattern: re.Pattern, label: str) -> str:
    if not isinstance(value, str) or not pattern.fullmatch(value):
        raise ValueError(label + " inválido")
    return value


def _micros(value: object, *, allow_zero: bool, maximum: Decimal) -> int:
    """Exact BRL at six decimal places: never silently round a cost estimate."""
    if isinstance(value, bool):
        raise ValueError("Valor financeiro inválido")
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise ValueError("Valor financeiro inválido") from exc
    if (not number.is_finite() or number < 0 or
            (not allow_zero and number == 0) or number > maximum or
            number * _SCALE != (number * _SCALE).to_integral_value()):
        raise ValueError("Custo deve ser BRL não negativo, com até 6 decimais")
    return int(number * _SCALE)


def _brl(micros: int) -> str:
    return str((Decimal(micros) / _SCALE).quantize(Decimal("0.000001")))


class MessageCostLedger:
    """SQLite sandbox ledger. Single database supports many isolated clinics.

    Clinic/month caps are immutable once set. Intent IDs are opaque random
    op-<32 hex> values: not patient identifiers, telephone numbers or messages.
    Actual charges may exceed reservations; those charges are recorded honestly
    and further spending is blocked, never discarded to invent a safe margin.
    """

    def __init__(self, db_path: str | Path):
        self.path = Path(db_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connection() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS message_cost_months (
                    clinic_id TEXT NOT NULL, month TEXT NOT NULL,
                    cap_micros INTEGER NOT NULL CHECK(cap_micros > 0),
                    PRIMARY KEY(clinic_id, month)
                );
                CREATE TABLE IF NOT EXISTS message_cost_intents (
                    clinic_id TEXT NOT NULL, month TEXT NOT NULL,
                    intent_id TEXT NOT NULL, reserved_micros INTEGER NOT NULL,
                    actual_micros INTEGER,
                    state TEXT NOT NULL CHECK(state IN (
                        'reserved','review_required','settled','released')),
                    PRIMARY KEY(clinic_id,intent_id),
                    FOREIGN KEY(clinic_id,month)
                      REFERENCES message_cost_months(clinic_id,month)
                );
                CREATE INDEX IF NOT EXISTS message_cost_month_index
                    ON message_cost_intents(clinic_id,month,state);
            """)

    @contextmanager
    def _connection(self):
        with closing(sqlite3.connect(
                str(self.path), timeout=15, isolation_level=None)) as db:
            db.execute("PRAGMA busy_timeout=15000")
            db.execute("PRAGMA foreign_keys=ON")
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

    @staticmethod
    def _used(db, clinic: str, month: str) -> int:
        row = db.execute("""
            SELECT COALESCE(SUM(
                CASE WHEN state='settled' THEN actual_micros
                     WHEN state IN ('reserved','review_required')
                          THEN reserved_micros ELSE 0 END),0)
            FROM message_cost_intents WHERE clinic_id=? AND month=?
        """, (clinic, month)).fetchone()
        return row[0]

    def reserve(self, *, clinic_id: str, month: str, intent_id: str,
                estimated_brl: object, monthly_cap_brl: object) -> dict:
        """Reserve room atomically. Replays cannot increase the monthly budget."""
        clinic = _identifier(clinic_id, _CLINIC, "Clínica")
        period = _identifier(month, _MONTH, "Mês")
        key = _identifier(intent_id, _OPERATION, "Operação opaca")
        cost = _micros(estimated_brl, allow_zero=False,
                       maximum=Decimal("10000"))
        cap = _micros(monthly_cap_brl, allow_zero=False,
                      maximum=Decimal("1000000"))
        with self._write() as db:
            # Validate immutable clinic/month budget BEFORE returning from a
            # replay. Otherwise an inconsistent cap can pass the idempotency
            # branch silently and hide a caller configuration mistake.
            bound = db.execute("""SELECT cap_micros FROM message_cost_months
                WHERE clinic_id=? AND month=?""", (clinic,period)).fetchone()
            if bound is not None and bound[0] != cap:
                raise ValueError("Teto mensal não pode mudar silenciosamente")
            old = db.execute("""SELECT month,reserved_micros,state
                FROM message_cost_intents WHERE clinic_id=? AND intent_id=?""",
                (clinic, key)).fetchone()
            if old is not None:
                if old[0] != period or old[1] != cost:
                    raise ValueError("Operação opaca reutilizada com parâmetros diferentes")
                # Replayed reservation is never a new send authorization. A
                # crash may have occurred after provider acceptance but before
                # its receipt. Keep the original intent and budget occupied;
                # only an independently reviewed worker may resolve it.
                return dict(allowed=False, state=old[2],
                            replay_blocked=True, idempotent=True,
                            manual_review_required=old[2] in (
                                "reserved", "review_required"),
                            sends_performed=0, billable_patients_created=0,
                            simulation_only=True)
            if bound is None:
                db.execute("""INSERT INTO message_cost_months VALUES(?,?,?)""",
                           (clinic,period,cap))
            used = self._used(db, clinic, period)
            if used + cost > cap:
                return dict(allowed=False, state="blocked_by_cost_cap",
                            idempotent=False, used_brl=_brl(used),
                            remaining_brl=_brl(max(0, cap-used)),
                            sends_performed=0, billable_patients_created=0,
                            simulation_only=True)
            db.execute("""INSERT INTO message_cost_intents
                (clinic_id,month,intent_id,reserved_micros,actual_micros,state)
                VALUES (?,?,?,?,NULL,'reserved')""",
                (clinic,period,key,cost))
            return dict(allowed=True, state="reserved", idempotent=False,
                        remaining_brl=_brl(cap-used-cost), sends_performed=0,
                        billable_patients_created=0, simulation_only=True)

    def settle(self, *, clinic_id: str, intent_id: str, actual_brl: object,
               authenticated_receipt: bool) -> dict:
        """Record an upstream-attested provider result, including any overrun.

        This does not verify a receipt itself. An adapter MUST authenticate the
        provider and map the receipt to this exact intent before calling.
        """
        clinic = _identifier(clinic_id, _CLINIC, "Clínica")
        key = _identifier(intent_id, _OPERATION, "Operação opaca")
        actual = _micros(actual_brl, allow_zero=True,
                         maximum=Decimal("1000000"))
        if authenticated_receipt is not True:
            raise PermissionError("Autenticação externa de recibo é obrigatória")
        with self._write() as db:
            row = db.execute("""SELECT month,state,actual_micros
                FROM message_cost_intents WHERE clinic_id=? AND intent_id=?""",
                (clinic,key)).fetchone()
            if row is None:
                raise LookupError("Reserva não existe na clínica")
            month,state,previous = row
            if state == "settled":
                if previous != actual:
                    raise ValueError("Recibo conflitante requer revisão humana")
                was_replay = True
            elif state in ("reserved","review_required"):
                db.execute("""UPDATE message_cost_intents
                    SET state='settled',actual_micros=?
                    WHERE clinic_id=? AND intent_id=?""",(actual,clinic,key))
                was_replay = False
            else:
                raise ValueError("Reserva liberada não pode ser liquidada")
            used = self._used(db, clinic, month)
            cap = db.execute("""SELECT cap_micros FROM message_cost_months
                WHERE clinic_id=? AND month=?""",(clinic,month)).fetchone()[0]
            return dict(state="settled", idempotent=was_replay,
                        over_monthly_cap=used > cap,
                        over_reserved_estimate=actual > db.execute(
                            """SELECT reserved_micros FROM message_cost_intents
                               WHERE clinic_id=? AND intent_id=?""",
                            (clinic,key)).fetchone()[0],
                        used_brl=_brl(used),
                        human_review_required=used > cap,
                        authenticated_upstream_only=True,
                        sends_performed_here=0, invoices_issued=0,
                        simulation_only=True)

    def hold_uncertain(self, *, clinic_id: str, intent_id: str) -> dict:
        """Quarantine uncertain provider outcomes; never retry automatically."""
        clinic = _identifier(clinic_id, _CLINIC, "Clínica")
        key = _identifier(intent_id, _OPERATION, "Operação opaca")
        with self._write() as db:
            row=db.execute("""SELECT state FROM message_cost_intents
                WHERE clinic_id=? AND intent_id=?""",(clinic,key)).fetchone()
            if row is None:
                raise LookupError("Operação inexistente")
            if row[0] == "reserved":
                db.execute("""UPDATE message_cost_intents
                    SET state='review_required' WHERE clinic_id=? AND intent_id=?""",
                    (clinic,key))
                state="review_required"
            else:
                state=row[0]
            return dict(state=state, replay_blocked=state != "reserved",
                        provider_message_sent_here=False, simulation_only=True)

    def release(self, *, clinic_id: str, intent_id: str,
                provider_confirmed_not_sent: bool) -> dict:
        """Only a proven unsent reservation may return its reserved budget."""
        clinic = _identifier(clinic_id, _CLINIC, "Clínica")
        key = _identifier(intent_id, _OPERATION, "Operação opaca")
        if provider_confirmed_not_sent is not True:
            raise PermissionError("Negativa explícita do transporte é obrigatória")
        with self._write() as db:
            row = db.execute("""SELECT state FROM message_cost_intents
                WHERE clinic_id=? AND intent_id=?""",(clinic,key)).fetchone()
            if row is None:
                raise LookupError("Reserva inexistente")
            if row[0] == "released":
                return dict(state="released",idempotent=True,simulation_only=True)
            if row[0] != "reserved":
                raise ValueError("Reserva não liberável sem resolução segura")
            db.execute("""UPDATE message_cost_intents SET state='released'
                WHERE clinic_id=? AND intent_id=?""",(clinic,key))
            return dict(state="released",idempotent=False,simulation_only=True)

    def month_summary(self, *, clinic_id: str, month: str) -> dict:
        clinic = _identifier(clinic_id, _CLINIC, "Clínica")
        period = _identifier(month, _MONTH, "Mês")
        with self._connection() as db:
            row = db.execute("""SELECT cap_micros FROM message_cost_months
                WHERE clinic_id=? AND month=?""",(clinic,period)).fetchone()
            counts = dict(db.execute("""SELECT state,COUNT(*)
                FROM message_cost_intents WHERE clinic_id=? AND month=?
                GROUP BY state""",(clinic,period)).fetchall())
            used = self._used(db,clinic,period)
        cap = row[0] if row else None
        return {
            "clinic_id": clinic, "month": period,
            "monthly_cap_brl": _brl(cap) if cap is not None else None,
            "used_brl": _brl(used),
            "remaining_brl": _brl(max(0,cap-used)) if cap is not None else None,
            "over_cap": cap is not None and used > cap,
            "pending_review": counts.get("review_required",0),
            "reserved": counts.get("reserved",0),
            "settled": counts.get("settled",0),
            "released": counts.get("released",0),
            "customer_charged_per_message": False,
            "customer_charged_per_professional": False,
            "patients_billed": 0, "messages_sent_here": 0,
            "production_approved": False, "simulation_only": True,
        }
