"""Caller-attested read-only calendar provenance before an offline offer.

Attestation is NOT OAuth or provider verification. Real connectors must verify
credentials/permissions outside this module and refresh before a booking write.
"""
from __future__ import annotations
from dataclasses import dataclass
from datetime import datetime, timedelta
import re
from .availability_contract import CalendarView, _fresh_slots

_ID = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$')

@dataclass(frozen=True)
class CalendarSource:
    clinic_id: str
    calendar_id: str
    provider: str
    revision: str
    read_scope_attested: bool
    synced_at: datetime
    revoked: bool = False

    def __post_init__(self):
        for field in (self.clinic_id, self.calendar_id, self.revision):
            if not isinstance(field, str) or not _ID.fullmatch(field):
                raise ValueError('Origem da agenda inválida')
        if self.provider not in {'google', 'offline_mock'}:
            raise ValueError('Provedor inválido')
        if type(self.read_scope_attested) is not bool or type(self.revoked) is not bool:
            raise ValueError('Autorização inválida')
        if not isinstance(self.synced_at, datetime) or self.synced_at.tzinfo is None or self.synced_at.utcoffset() is None:
            raise ValueError('Sincronização sem fuso')


def prepare_readonly_offer(view: CalendarView, source: CalendarSource, *, clinic_id: str,
                           allowed_calendar_ids: tuple[str, ...], now: datetime) -> dict:
    if not isinstance(view, CalendarView) or not isinstance(source, CalendarSource):
        raise TypeError('Agenda inválida')
    if not isinstance(allowed_calendar_ids, tuple) or not allowed_calendar_ids:
        raise PermissionError('Calendários não autorizados')
    if not isinstance(clinic_id, str) or view.clinic_id != clinic_id or source.clinic_id != clinic_id:
        raise PermissionError('Clínica incorreta')
    if source.revoked or not source.read_scope_attested or source.calendar_id not in allowed_calendar_ids:
        raise PermissionError('Escopo ausente ou revogado')
    # Cannot rely on future or stale attestation just because the view is fresh.
    if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
        raise ValueError('Relógio inválido')
    delta = (now - source.synced_at).total_seconds()
    if delta < -30 or delta > 300 or abs((view.fetched_at - source.synced_at).total_seconds()) > 60:
        raise ValueError('Origem desatualizada ou inconsistente')
    slots = _fresh_slots(view, now=now, max_age_seconds=300)
    return {'clinic_id': clinic_id, 'available_count': len(slots),
            'revision': source.revision, 'provider': source.provider,
            'calendar_source_is_upstream_attested': True,
            'verified_by_google_here': False, 'read_only': True,
            'requires_fresh_provider_read_before_second_click': True,
            'booking_performed': False}
