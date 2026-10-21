"""OFFLINE orchestration: clinic-scoped Google busy reads -> NEXUS agenda.

Composes already tested Google reader and durable scheduling refresh while
forcing a caller-supplied test transport (no network). Never accepts a real
OAuth callback / Google token on its own. Does not write events, send messages
or confirm an appointment. A successful zero-busy result NEVER generates slots.

The trusted backend must supply the pre-authorized clinic identity, fixture
grant and exact scoped calendar bindings. Production requires real OAuth
consent, secure token storage, identity, LGPD and confirmed API capabilities.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Callable, Mapping, Any

from .durable_agenda import DurableAgenda
from .google_clinic_reader import ClinicGoogleReadGrant, read_scoped_google_busy
from .google_gate import (
    CalendarScope, RefreshSummary, GoogleReadOnlyGate,
)
from .google_readonly import CalendarReadOnlyError


def refresh_scoped_google_fixtures(
        *, agenda: DurableAgenda, clinic_id: str,
        grant: ClinicGoogleReadGrant,
        scopes: tuple[CalendarScope, ...],
        now: datetime,
        page_loader: Callable[[str, Mapping[str, str]], dict[str, Any]],
        calendar_timezone: str = "America/Sao_Paulo",
) -> RefreshSummary:
    """Atomically replace Google blockers ONLY after every scoped mock read.

    Requires every slot's professional/unit mapping to have one scoped
    calendar, all calendars to belong to the same clinic, a fresh test
    credential and a mock page_loader. The method is intentionally impossible
    to call without an injected transport so no accidental Google network.
    """
    if type(agenda) is not DurableAgenda:
        raise TypeError("Agenda local durável obrigatória")
    if type(clinic_id) is not str or not clinic_id:
        raise ValueError("Clínica obrigatória")
    # The target SQLite tenant is a separate authority from the caller's
    # clinic_id and the Google grant. Bind all THREE identities before reading
    # a provider page or altering any appointment blocker. Without this, a
    # scoped grant for clinic A could refresh a clinic B agenda that happens
    # to use the same practitioner/unit IDs.
    if agenda.lock.clinic_id != clinic_id:
        raise PermissionError("Agenda local pertence a outra clínica")
    if type(grant) is not ClinicGoogleReadGrant:
        raise TypeError("Credencial de testes por clínica obrigatória")
    if grant.clinic_id != clinic_id:
        raise PermissionError("Credencial da clínica não confere")
    if (not grant.clinic_consented_upstream or
            not grant.operator_authorized_upstream or grant.integration_paused):
        raise PermissionError("Integração da clínica está pausada")
    if type(scopes) is not tuple or not scopes:
        raise ValueError("Mapa de profissionais/calendários obrigatório")
    if any(type(s) is not CalendarScope for s in scopes):
        raise ValueError("Escopo profissional/unidade inválido")
    if set(scopes) != set(grant.calendar_scopes) or len(scopes) != len(grant.calendar_scopes):
        raise PermissionError("Mapa de calendários divergente da autorização")
    if not callable(page_loader):
        raise TypeError("Somente transporte simulado injetado")
    if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("Horário da leitura com fuso obrigatório")
    # Stop BEFORE entering the read/sync transaction if the provider grant
    # has already expired or has under two minutes remaining.
    if now + timedelta(minutes=2) >= grant.expires_at:
        raise PermissionError("Credencial Google fictícia vencida ou prestes a vencer")

    def scope_reader(scope: CalendarScope, instant: datetime):
        # Called under the durable agenda lock by GoogleReadOnlyGate. Read
        # only future configured local slots; do not infer free slots from
        # Google events or arbitrary input from a patient/client.
        matches = [
            slot for slot in agenda.slots.values()
            if (slot.professional_id, slot.unit_id) ==
               (scope.professional_id, scope.unit_id) and slot.end > instant
        ]
        if not matches:
            # No future local slot means no useful Google snapshot. A full
            # refresh is denied instead of marking unknown busy data as free.
            raise CalendarReadOnlyError("Sem vagas futuras configuradas para esse escopo")
        start = min(s.start for s in matches)
        end = max(s.end for s in matches)
        if end - start > timedelta(days=46):
            raise CalendarReadOnlyError("Cobertura excede janela de consulta segura")
        return read_scoped_google_busy(
            grant=grant, clinic_id=clinic_id, scope=scope,
            period_start=start, period_end=end, now=instant,
            page_loader=page_loader,
            calendar_timezone=calendar_timezone,
        )

    # GoogleReadOnlyGate validates complete scope coverage, freshness,
    # cross-clinic response consistency, and all-or-nothing atomic update.
    return GoogleReadOnlyGate(agenda, scopes, scope_reader)(
        now
    )
