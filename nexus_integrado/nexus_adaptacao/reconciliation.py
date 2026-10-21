"""Auditoria segura, somente leitura, de espelhos locais no calendário externo.

Não infere identidade a partir do horário. Somente vínculos verificados por uma
etapa autenticada futura podem ser fornecidos pelo chamador. Relatório agregado,
sem dados clínicos, telefones, horários ou identificadores de pacientes.

Este diagnóstico NÃO autoriza escrita no Google nem libera bloqueios espelhados:
ainda é necessário controlar a versão dos eventos e a saga de compensação.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta

from .durable_agenda import DurableAgenda
from .google_gate import CalendarScope
from .google_readonly import CalendarReadOnlyError, GoogleBusySnapshot
from .rules import _ensure_aware, _overlap


@dataclass(frozen=True)
class VerifiedMirrorLink:
    """Vínculo explícito: o chamador precisa obter origem e autoria confiáveis.

    external_blocker_id é o ID pseudonimizado `google:<digest>` da leitura,
    NUNCA um ID inferido por coincidência de horário. Links não verificados não
    devem ser criados por este módulo.
    """
    booking_id: str
    calendar_id: str
    external_blocker_id: str

    def __post_init__(self):
        if not all(isinstance(x, str) and x.strip() and len(x) <= 512 for x in
                   (self.booking_id, self.calendar_id, self.external_blocker_id)):
            raise ValueError('Vínculo incompleto')
        if not self.external_blocker_id.startswith('google:'):
            raise ValueError('Vínculo deve referenciar um bloqueio Google')


@dataclass(frozen=True)
class ReconciliationReport:
    status: str
    issues: dict[str, int]
    mirrors_validated: int
    active_bookings: int
    external_blockers: int
    calendars_checked: int
    demo_only: bool = True
    google_written: bool = False


def reconcile(agenda: DurableAgenda, scopes, snapshots, links=(), *, now: datetime,
              max_age: timedelta = timedelta(minutes=2)) -> ReconciliationReport:
    """Audita uma fotografia COMPLETA e recente com escopos não ambíguos.

    Falha fechada em leituras parciais, vencidas, adulteradas, sem cobertura,
    repetição de IDs ou bindings duplicados. Divergências reais são reportadas,
    sem tentativa automática de corrigir agenda ou descartar bloqueios.
    """
    if not isinstance(agenda, DurableAgenda):
        raise TypeError('Agenda durável necessária')
    _ensure_aware(now)
    if not isinstance(max_age, timedelta) or not timedelta(0) < max_age <= timedelta(minutes=5):
        raise ValueError('Validade inválida')
    scopes, snapshots, links = tuple(scopes), tuple(snapshots), tuple(links)
    if not scopes or any(not isinstance(s, CalendarScope) for s in scopes):
        raise ValueError('Escopos explícitos obrigatórios')
    if any(not isinstance(s, GoogleBusySnapshot) for s in snapshots):
        raise CalendarReadOnlyError('Fotografia de agenda inválida')
    if any(not isinstance(link, VerifiedMirrorLink) for link in links):
        raise ValueError('Vínculo não verificado')
    by_calendar = {s.calendar_id: s for s in scopes}
    by_pair = {(s.professional_id, s.unit_id): s for s in scopes}
    if len(by_calendar) != len(scopes) or len(by_pair) != len(scopes):
        raise ValueError('Calendários ambíguos')
    snapshot_by_calendar = {s.calendar_id: s for s in snapshots}
    if len(snapshot_by_calendar) != len(snapshots) or set(snapshot_by_calendar) != set(by_calendar):
        raise CalendarReadOnlyError('Cobertura de calendários incompleta')
    if len(set(x.booking_id for x in links)) != len(links) or \
       len(set((x.calendar_id, x.external_blocker_id) for x in links)) != len(links):
        raise ValueError('Vínculos duplicados')
    if any(x.calendar_id not in by_calendar for x in links):
        raise ValueError('Vínculo de outra agenda')

    with agenda.lock:
        required_pairs = {(s.professional_id, s.unit_id) for s in agenda.slots.values()}
        if required_pairs != set(by_pair):
            raise CalendarReadOnlyError('Profissional/unidade sem cobertura')
        active = {b.booking_id: b for b in agenda.bookings.values() if b.status != 'cancelled'}
        for booking in active.values():
            if booking.slot_id not in agenda.slots or booking.service_id not in agenda.services:
                raise CalendarReadOnlyError('Agendamento local com referência inválida')
        seen_external = set()
        blockers = {}
        for calendar_id, scope in by_calendar.items():
            snap = snapshot_by_calendar[calendar_id]
            if (snap.professional_id, snap.unit_id) != (scope.professional_id, scope.unit_id):
                raise CalendarReadOnlyError('Leitura de profissional/unidade divergente')
            try:
                _ensure_aware(snap.fetched_at)
                age = now - snap.fetched_at
            except (TypeError, ValueError):
                raise CalendarReadOnlyError('Relógio inválido') from None
            if not -timedelta(seconds=30) <= age <= max_age:
                raise CalendarReadOnlyError('Fotografia vencida ou futura')
            relevant_slots = (s for s in agenda.slots.values() if
                              (s.professional_id, s.unit_id) ==
                              (scope.professional_id, scope.unit_id) and s.end > now)
            if any(not snap.covers(s.start, s.end) for s in relevant_slots):
                raise CalendarReadOnlyError('Janela de leitura incompleta')
            for block in snap.blockers:
                if not block.appointment_id.startswith('google:') or block.status != 'confirmed' or \
                   (block.professional_id, block.unit_id) != (scope.professional_id, scope.unit_id):
                    raise CalendarReadOnlyError('Bloqueio malformado ou fora do escopo')
                if block.appointment_id in seen_external:
                    raise CalendarReadOnlyError('Bloqueio externo duplicado')
                seen_external.add(block.appointment_id)
                blockers[(calendar_id, block.appointment_id)] = block

        issues = Counter()
        validated = set()
        linked_external = set()
        for link in links:
            booking = active.get(link.booking_id)
            if booking is None:
                issues['link_without_active_booking'] += 1
                continue
            local = agenda._as_appointment(booking)
            scope = by_calendar[link.calendar_id]
            if (local.professional_id, local.unit_id) != (scope.professional_id, scope.unit_id):
                issues['link_wrong_professional_or_unit'] += 1
                continue
            external = blockers.get((link.calendar_id, link.external_blocker_id))
            if external is None:
                issues['linked_external_event_missing_or_moved'] += 1
                continue
            linked_external.add((link.calendar_id, link.external_blocker_id))
            if local.start != external.start or local.end != external.end:
                issues['linked_event_schedule_changed'] += 1
                continue
            validated.add(link.booking_id)

        for booking_id, booking in active.items():
            if booking_id not in validated and not any(l.booking_id == booking_id for l in links):
                issues['local_booking_unlinked'] += 1
            local = agenda._as_appointment(booking)
            for key, external in blockers.items():
                if key in linked_external:
                    continue
                if external.professional_id == local.professional_id and _overlap(
                        external.start, external.end, local.start, local.end):
                    issues['unlinked_external_professional_overlap'] += 1
                elif external.unit_id == local.unit_id and local.resource_ids.intersection(external.resource_ids) and \
                        _overlap(external.start, external.end, local.start, local.end):
                    issues['unlinked_external_resource_overlap'] += 1
        issue_map = dict(sorted((k,v) for k,v in issues.items() if v))
        return ReconciliationReport('attention_required' if issue_map else 'consistent_mirrors',
                                    issue_map, len(validated), len(active), len(blockers), len(scopes))
