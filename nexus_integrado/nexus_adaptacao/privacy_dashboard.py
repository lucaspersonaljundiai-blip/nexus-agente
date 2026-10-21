"""Privacy-minimal clinic KPIs, with suppression of sparse cohorts.

This isolated presentation helper cannot fetch patient data. The application
must enforce tenant permissions before ever calling it.
"""
from __future__ import annotations
from .aggregate_metrics import PeriodTotals, build_clinic_summary


def safe_dashboard_snapshot(totals: PeriodTotals, *, minimum_cohort: int = 10) -> dict:
    if not isinstance(totals, PeriodTotals):
        raise TypeError('Only validated aggregates are accepted')
    if type(minimum_cohort) is not int or not 5 <= minimum_cohort <= 100:
        raise ValueError('Cohort threshold invalid')
    # Avoid percentages / counts that could reveal an individual's outcome in
    # very small clinics or low-volume pilot periods.
    if totals.available_slots < minimum_cohort or totals.filled_slots < minimum_cohort:
        return {'status': 'suppressed_low_volume', 'minimum_cohort': minimum_cohort,
                'metrics': None, 'contains_patient_data': False,
                'sends_to_external_analytics': False}
    summary = build_clinic_summary(totals)
    return {'status': 'aggregate_only', 'minimum_cohort': minimum_cohort,
            'metrics': summary, 'contains_patient_data': False,
            'sends_to_external_analytics': False,
            'tenant_authorization_must_be_enforced_upstream': True}
