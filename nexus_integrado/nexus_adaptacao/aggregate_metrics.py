"""Privacy-preserving aggregate clinic performance indicators (offline only).

Never count rescheduled/advanced appointments as new bookings or revenue.
No patient-level data, names, clinical events or phone numbers enter this module.
"""
from __future__ import annotations
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP

@dataclass(frozen=True)
class PeriodTotals:
    available_slots: int
    filled_slots: int
    cancelled_slots: int
    recovered_cancelled_slots: int
    offers_delivered: int
    offers_accepted: int
    net_new_bookings: int
    advanced_appointments: int
    interruptions_to_professional: int

    def __post_init__(self):
        for value in vars(self).values():
            if type(value) is not int or value < 0:
                raise ValueError('Contagem agregada inválida')
        if self.filled_slots > self.available_slots:
            raise ValueError('Ocupação maior que a capacidade')
        if self.recovered_cancelled_slots > self.cancelled_slots:
            raise ValueError('Recuperações maiores que cancelamentos')
        if self.offers_accepted > self.offers_delivered:
            raise ValueError('Aceites maiores que ofertas entregues')
        if self.net_new_bookings > self.filled_slots:
            raise ValueError('Novos agendamentos acima de ocupação')


def _pct(numerator: int, denominator: int) -> str | None:
    if denominator == 0:
        return None
    return str((Decimal(numerator) * 100 / Decimal(denominator)).quantize(
        Decimal('.01'), rounding=ROUND_HALF_UP))


def build_clinic_summary(totals: PeriodTotals) -> dict:
    if not isinstance(totals, PeriodTotals):
        raise TypeError('Entrada agregada inválida')
    return {
        'utilization_pct': _pct(totals.filled_slots, totals.available_slots),
        'cancellation_recovery_pct': _pct(totals.recovered_cancelled_slots, totals.cancelled_slots),
        'poll_acceptance_pct': _pct(totals.offers_accepted, totals.offers_delivered),
        'net_new_bookings': totals.net_new_bookings,
        'advanced_appointments': totals.advanced_appointments,
        'incremental_booking_count': totals.net_new_bookings,
        'professional_interruptions': totals.interruptions_to_professional,
        'source': 'operator_supplied_aggregates',
        'real_patient_data_accessed': False,
        'not_revenue_evidence': True,
    }
