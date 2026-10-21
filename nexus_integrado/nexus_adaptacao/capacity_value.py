"""Conservative value proxy for an appointment agenda: no speculative revenue."""
from __future__ import annotations
from dataclasses import dataclass
from .aggregate_metrics import PeriodTotals, build_clinic_summary


@dataclass(frozen=True)
class RecoveryPeriod:
    totals: PeriodTotals
    unique_cancelled_slots_rebooked: int

    def __post_init__(self):
        if not isinstance(self.totals, PeriodTotals):
            raise ValueError("Totais inválidos")
        if type(self.unique_cancelled_slots_rebooked) is not int or not (0 <= self.unique_cancelled_slots_rebooked <= self.totals.recovered_cancelled_slots):
            raise ValueError("Vagas inválidas")
        if self.unique_cancelled_slots_rebooked > self.totals.filled_slots:
            raise ValueError("Ocupação inválida")


def operational_value(period: RecoveryPeriod) -> dict:
    """Distinct recovered slots are not added again to global filled counts."""
    if not isinstance(period, RecoveryPeriod):
        raise TypeError("Entrada inválida")
    summary = build_clinic_summary(period.totals)
    return {"rebooked_cancelled_slots": period.unique_cancelled_slots_rebooked,
            "net_new_bookings": period.totals.net_new_bookings,
            "advanced_appointments": period.totals.advanced_appointments,
            "observed_filled_slots": period.totals.filled_slots,
            "utilization_pct": summary["utilization_pct"],
            "do_not_sum_components_to_claim_incremental_revenue": True,
            "no_financial_value_inferred": True}
