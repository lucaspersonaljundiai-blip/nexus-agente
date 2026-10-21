"""Tenant-scoped, least-privilege access gates for an offline clinic dashboard.

Authentication and session validation MUST happen upstream; these are policy
checks over caller assertions, not a replacement for server-side auth.
"""
from __future__ import annotations
from dataclasses import dataclass
import re
from .aggregate_metrics import PeriodTotals
from .privacy_dashboard import safe_dashboard_snapshot

_ID = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$')

@dataclass(frozen=True)
class ClinicOperator:
    clinic_id: str
    role: str
    authenticated_upstream: bool
    session_fresh_upstream: bool
    emergency_paused: bool = False

    def __post_init__(self):
        if not isinstance(self.clinic_id, str) or not _ID.fullmatch(self.clinic_id):
            raise ValueError('Clínica inválida')
        if self.role not in {'owner', 'manager', 'professional', 'reception'}:
            raise ValueError('Papel inválido')
        if any(type(v) is not bool for v in (self.authenticated_upstream,
                self.session_fresh_upstream, self.emergency_paused)):
            raise ValueError('Sessão inválida')


def guarded_dashboard(operator: ClinicOperator, *, requested_clinic_id: str,
                      totals: PeriodTotals, minimum_cohort: int = 10) -> dict:
    if not isinstance(operator, ClinicOperator) or not isinstance(requested_clinic_id, str):
        raise PermissionError('Autorização ausente')
    if (not operator.authenticated_upstream or not operator.session_fresh_upstream or
            operator.emergency_paused or operator.clinic_id != requested_clinic_id or
            operator.role not in {'owner', 'manager'}):
        raise PermissionError('Painel gerencial não autorizado')
    out = safe_dashboard_snapshot(totals, minimum_cohort=minimum_cohort)
    return {**out, 'clinic_id': requested_clinic_id,
            'authorization_is_caller_attested': True, 'clinical_briefing_included': False}
