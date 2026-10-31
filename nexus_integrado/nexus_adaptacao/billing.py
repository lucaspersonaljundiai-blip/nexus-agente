"""NEXUS billing sandbox: one clinic subscription + monthly unique patients served.

Offline-only prototype. Do not use this module to invoice real clinics. The Meta
transport must authenticate incoming delivery receipts before calling record_delivery.
No phones, names, clinical content or message text are stored in this ledger.
"""
from __future__ import annotations

from dataclasses import dataclass
from contextlib import contextmanager
from datetime import datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import hashlib
import hmac
from pathlib import Path
import re
import sqlite3
from zoneinfo import ZoneInfo

_TZ = ZoneInfo("America/Sao_Paulo")
_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$")
_MONTH = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")
_TWO = Decimal("0.01")


def _id(value: str) -> str:
    if not isinstance(value, str) or not _ID.fullmatch(value):
        raise ValueError("Identificador inválido")
    return value


def _price(value: object) -> Decimal:
    # Decimal(True) == Decimal(1): never interpret a Boolean as a price.
    if type(value) is bool:
        raise ValueError("Preço inválido")
    try:
        result = Decimal(value)
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValueError("Preço inválido") from exc
    if not result.is_finite() or result < 0 or result.quantize(_TWO) != result:
        raise ValueError("Preço inválido")
    return result


def _month(value: str) -> str:
    if not isinstance(value, str) or not _MONTH.fullmatch(value):
        raise ValueError("Mês de faturamento inválido")
    return value


@dataclass(frozen=True)
class ClinicPlan:
    """Commercial proposal, not a published price list; no charge per doctor."""
    name: str
    monthly_brl: Decimal
    included_patients: int
    excess_patient_brl: Decimal

    def __post_init__(self):
        _id(self.name)
        object.__setattr__(self, "monthly_brl", _price(self.monthly_brl))
        object.__setattr__(self, "excess_patient_brl", _price(self.excess_patient_brl))
        if type(self.included_patients) is not int or self.included_patients < 1:
            raise ValueError("Franquia inválida")


# Financial hypotheses only. Not approved commercial offers.
SIMULATION_PLANS = {
    "essencial": ClinicPlan("essencial", Decimal("697.00"), 300, Decimal("2.50")),
    "avancado": ClinicPlan("avancado", Decimal("1197.00"), 800, Decimal("1.80")),
}


def quote(plan: ClinicPlan, count: int, *, base_discount: Decimal = Decimal("0"),
          observation: bool = False) -> dict:
    """Discount affects base only; no automatic real invoice in observer month."""
    if type(count) is not int or count < 0:
        raise ValueError("Quantidade de pacientes inválida")
    # Boolean flags accidentally passed as monetary values would silently
    # turn a 100%-discount or a free trial on/off; require intentional types.
    if type(base_discount) is bool:
        raise ValueError("Desconto inválido")
    if type(observation) is not bool:
        raise ValueError("Mês de observação deve ser booleano")
    try:
        discount = Decimal(base_discount)
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValueError("Desconto inválido") from exc
    if not discount.is_finite() or not Decimal(0) <= discount <= Decimal(1):
        raise ValueError("Desconto inválido")
    if not isinstance(plan, ClinicPlan):
        raise TypeError("Plano inválido")
    overage = max(0, count - plan.included_patients)
    discount_value = (plan.monthly_brl * discount).quantize(_TWO, rounding=ROUND_HALF_UP)
    overage_brl = overage * plan.excess_patient_brl
    total = Decimal(0) if observation else plan.monthly_brl - discount_value + overage_brl
    return {
        "plan": plan.name, "included_patients": plan.included_patients,
        "patients_served": count, "excess_patients": overage,
        "base_brl": str(plan.monthly_brl),
        "base_discount_brl": str(discount_value),
        "excess_unit_brl": str(plan.excess_patient_brl),
        "excess_total_brl": str(overage_brl),
        "total_brl": str(total.quantize(_TWO)),
        "observation_free": observation, "simulation_only": True,
        "provider_message_cost_not_included": True,
    }


def franchise_notice(count: int, included_patients: int | None) -> dict:
    """Local consumption snapshot, not a charge or a dispatched notification.

    Thresholds use exact integer ratios, never a rounded display percentage.
    Missing configuration is explicit; no simulation plan is chosen implicitly.
    """
    if type(count) is not int or count < 0:
        raise ValueError("Quantidade de pacientes inválida")
    if included_patients is not None and (type(included_patients) is not int or included_patients < 1):
        raise ValueError("Franquia inválida")
    if included_patients is None:
        state = "unconfigured"
        text = "Franquia não configurada; consumo relativo indisponível."
    elif count > included_patients:
        state = "exceeded"
        text = f"Franquia ultrapassada: {count - included_patients} pessoa(s) acima do limite mensal configurado."
    elif count == included_patients:
        state = "reached_100"
        text = "100% da franquia mensal utilizada."
    elif count * 5 >= included_patients * 4:
        state = "reached_80"
        text = "Consumo atingiu pelo menos 80% da franquia mensal e permanece abaixo de 100%."
    else:
        state = "below_80"
        text = "Consumo abaixo de 80% da franquia mensal."
    return {"state": state, "text": text + " Informação local de consumo; não é cobrança nem aviso enviado.",
            "patients_unique": count, "included_patients": included_patients,
            "excess_patients": None if included_patients is None else max(0, count - included_patients),
            "simulation_only": True, "notification_sent": False, "charged": False}


def suggest_plan(expected_patients: int, *,
                 plans: dict[str, ClinicPlan] | None = None,
                 base_discount: Decimal = Decimal("0")) -> dict:
    """Advise the cheapest simulated plan for a forecast, never switch contracts."""
    options = plans if plans is not None else SIMULATION_PLANS
    if not isinstance(options, dict) or not options:
        raise ValueError("Catálogo de planos vazio")
    prices = []
    for key, plan in options.items():
        if not isinstance(plan, ClinicPlan) or key != plan.name:
            raise ValueError("Catálogo inválido")
        estimate = quote(plan, expected_patients, base_discount=base_discount)
        prices.append((Decimal(estimate["total_brl"]), plan.monthly_brl, key))
    minimum = min(prices)
    return {
        "suggested_plan": minimum[2],
        "expected_patients": expected_patients,
        "estimated_total_brl": str(minimum[0]),
        "simulation_only": True,
        "changes_contract": False,
        "note": "Sugestão financeira apenas; a clínica aprova a mudança para o próximo ciclo.",
    }


class BillingLedger:
    """Append-only service-delivery evidence partitioned by clinic and calendar month.

    Required upstream contract: delivery receipts are verified and their message
    IDs are mapped to a patient-authorized service reply. Receipt status must be
    delivered/read; pending/sent/failed, mass marketing, reminders, unsolicited
    messages and internal handoffs never count.
    """

    def __init__(self, db_path: str | Path, *, hmac_key: bytes):
        if not isinstance(hmac_key, bytes) or len(hmac_key) < 32:
            raise ValueError("Chave HMAC separada por ambiente, 32+ bytes")
        self._key = hmac_key
        self.path = Path(db_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connection() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS service_deliveries (
                    clinic_id TEXT NOT NULL, message_id TEXT NOT NULL,
                    patient_digest TEXT NOT NULL, billing_month TEXT NOT NULL,
                    delivered_at TEXT NOT NULL,
                    PRIMARY KEY (clinic_id, message_id)
                );
                CREATE TABLE IF NOT EXISTS patients_served (
                    clinic_id TEXT NOT NULL, billing_month TEXT NOT NULL,
                    patient_digest TEXT NOT NULL, first_message_id TEXT NOT NULL,
                    PRIMARY KEY(clinic_id,billing_month,patient_digest)
                );
                CREATE TABLE IF NOT EXISTS monthly_contracts (
                    clinic_id TEXT NOT NULL, billing_month TEXT NOT NULL,
                    plan TEXT NOT NULL, base_brl TEXT NOT NULL,
                    included_patients INTEGER NOT NULL, excess_brl TEXT NOT NULL,
                    base_discount TEXT NOT NULL, observation INTEGER NOT NULL,
                    PRIMARY KEY (clinic_id, billing_month)
                );
            """)

    @contextmanager
    def _connection(self):
        db = sqlite3.connect(str(self.path), timeout=15, isolation_level=None)
        try:
            db.execute("PRAGMA busy_timeout=15000")
            yield db
        finally:
            db.close()

    def _digest(self, clinic_id: str, patient_external_id: str) -> str:
        if not isinstance(patient_external_id, str) or not patient_external_id.strip() or len(patient_external_id) > 256:
            raise ValueError("Identidade de paciente inválida")
        # Upstream must provide a stable, verified patient identity (prefer an ID
        # scoped to clinic). Raw identifiers never go to SQLite.
        material = (clinic_id + "\x00" + patient_external_id).encode("utf-8")
        return hmac.new(self._key, material, hashlib.sha256).hexdigest()

    def record_delivery(self, *, clinic_id: str, patient_external_id: str,
                        message_id: str, delivered_at: datetime,
                        status: str, message_kind: str) -> dict:
        _id(clinic_id)
        _id(message_id)
        if not isinstance(delivered_at, datetime) or delivered_at.tzinfo is None or delivered_at.utcoffset() is None:
            raise ValueError("Entrega precisa de data com fuso")
        if status not in {"delivered", "read"} or message_kind != "patient_service_reply":
            return {"counted": False, "reason": "not_eligible", "simulation_only": True}
        digest = self._digest(clinic_id, patient_external_id)
        stamp = delivered_at.isoformat()
        month = delivered_at.astimezone(_TZ).strftime("%Y-%m")
        with self._connection() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                previous = db.execute("""SELECT patient_digest, billing_month FROM service_deliveries
                    WHERE clinic_id=? AND message_id=?""", (clinic_id, message_id)).fetchone()
                if previous:
                    if previous != (digest, month):
                        raise ValueError("Mesmo evento de entrega com identidade ou mês diferente")
                    result = {"counted": False, "reason": "duplicate_message", "month": month,
                              "simulation_only": True}
                else:
                    db.execute("""INSERT INTO service_deliveries
                        (clinic_id,message_id,patient_digest,billing_month,delivered_at)
                        VALUES (?,?,?,?,?)""", (clinic_id, message_id, digest, month, stamp))
                    inserted = db.execute("""INSERT OR IGNORE INTO patients_served
                        (clinic_id,billing_month,patient_digest,first_message_id) VALUES (?,?,?,?)""",
                        (clinic_id, month, digest, message_id)).rowcount
                    result = {"counted": bool(inserted),
                              "reason": "new_patient" if inserted else "already_served",
                              "month": month, "simulation_only": True}
                db.commit()
                return result
            except Exception:
                db.rollback()
                raise

    def count(self, clinic_id: str, month: str) -> int:
        _id(clinic_id)
        _month(month)
        with self._connection() as db:
            return db.execute("""SELECT COUNT(*) FROM patients_served
                WHERE clinic_id=? AND billing_month=?""", (clinic_id, month)).fetchone()[0]

    def lock_month(self, clinic_id: str, month: str, plan: ClinicPlan, *,
                   founder_base_discount: Decimal = Decimal(0),
                   observation: bool = False):
        """Immutable plan snapshot per clinic/month; prevents retroactive rate edits."""
        _id(clinic_id)
        _month(month)
        sample = quote(plan, 0, base_discount=founder_base_discount, observation=observation)
        snapshot = (clinic_id, month, plan.name, str(plan.monthly_brl),
                    plan.included_patients, str(plan.excess_patient_brl),
                    str(Decimal(founder_base_discount)), int(observation))
        with self._connection() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                old = db.execute("SELECT clinic_id,billing_month,plan,base_brl,included_patients,"
                                 "excess_brl,base_discount,observation FROM monthly_contracts "
                                 "WHERE clinic_id=? AND billing_month=?", (clinic_id, month)).fetchone()
                if old:
                    # Permit semantically equivalent decimal encodings, but never a change of terms.
                    if (old[2] != plan.name or _price(old[3]) != plan.monthly_brl or
                        old[4] != plan.included_patients or _price(old[5]) != plan.excess_patient_brl or
                        Decimal(old[6]) != Decimal(founder_base_discount) or old[7] != int(observation)):
                        raise ValueError("Contrato mensal já travado em condições diferentes")
                else:
                    db.execute("INSERT INTO monthly_contracts VALUES (?,?,?,?,?,?,?,?)", snapshot)
                db.commit()
            except Exception:
                db.rollback()
                raise
        return sample

    def monthly_summary(self, clinic_id: str, month: str) -> dict:
        _id(clinic_id)
        _month(month)
        with self._connection() as db:
            row = db.execute("""SELECT plan,base_brl,included_patients,excess_brl,base_discount,observation
                FROM monthly_contracts WHERE clinic_id=? AND billing_month=?""",
                (clinic_id, month)).fetchone()
        if row is None:
            raise LookupError("Contrato mensal não configurado")
        name, base, included, overage, discount, observation = row
        plan = ClinicPlan(name, Decimal(base), included, Decimal(overage))
        report = quote(plan, self.count(clinic_id, month),
                       base_discount=Decimal(discount), observation=bool(observation))
        report["clinic_id"] = clinic_id
        report["month"] = month
        report["franchise_percent_used"] = str(
            (Decimal(report["patients_served"]) * 100 / included).quantize(_TWO))
        report["approaching_limit"] = report["patients_served"] >= included * Decimal("0.8")
        report["franchise_notice"] = franchise_notice(report["patients_served"], included)
        return report
