"""Read-only Google Events API adapter with strict per-clinic credential scope.

This adapter reuses NEXUS's existing GET-only reader; it does NOT implement
OAuth consent, token refresh, writes, or production approval. A trusted runtime
must obtain, secure and revoke each clinic's credentials independently. No
patient names/titles, clinical text, or secrets are returned or persisted.

Successful empty Google events merely mean no BUSY events were found in the
covered window, NEVER that a configured appointment slot exists.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
import re
from typing import Callable, Mapping, Any

from .google_gate import CalendarScope
from .google_readonly import (
    CalendarReadOnlyError, GoogleBusySnapshot, fetch_google_busy_snapshot,
)

_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}\Z")
_READ_SCOPE = "https://www.googleapis.com/auth/calendar.events.readonly"


@dataclass(frozen=True)
class ClinicGoogleReadGrant:
    """Ephemeral provider token supplied by separately approved clinic OAuth.

    The fields are ATTESTED by the caller and do not themselves prove OAuth.
    Never serialize this object or use it as a public HTTP request body.
    """
    clinic_id: str
    calendar_ids: tuple[str, ...]
    granted_scopes: tuple[str, ...]
    expires_at: datetime
    bearer_token: str = field(repr=False, compare=False)
    clinic_consented_upstream: bool = False
    operator_authorized_upstream: bool = False
    integration_paused: bool = True
    # Trusted operator must bind each allowlisted calendar to exactly one
    # professional/unit. Calendar IDs alone cannot authorize a read scope.
    calendar_scopes: tuple[CalendarScope, ...] = ()
    # A grant created by mock OAuth MUST require an injected fixture transport.
    # Default is false to preserve externally authorized, reviewed grants.
    fixture_only: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.clinic_id, str) or not _ID.fullmatch(self.clinic_id):
            raise ValueError("Clínica inválida")
        if (not isinstance(self.calendar_ids, tuple) or not self.calendar_ids
                or len(self.calendar_ids) > 100
                or any(not isinstance(c, str) or not c.strip() or
                       len(c) > 250 or c.strip().lower() in (
                           "primary", "personal", "principal", "default")
                       for c in self.calendar_ids)
                or len(set(self.calendar_ids)) != len(self.calendar_ids)):
            raise ValueError("Agendas autorizadas inválidas")
        if (type(self.calendar_scopes) is not tuple or
                not self.calendar_scopes or len(self.calendar_scopes) > 100 or
                any(type(scope) is not CalendarScope
                    for scope in self.calendar_scopes) or
                len({scope.calendar_id for scope in self.calendar_scopes}) !=
                    len(self.calendar_scopes) or
                len({(scope.professional_id, scope.unit_id)
                     for scope in self.calendar_scopes}) != len(self.calendar_scopes) or
                {scope.calendar_id for scope in self.calendar_scopes} !=
                    set(self.calendar_ids)):
            raise ValueError("Vínculo calendário/profissional/unidade incompleto")
        if (type(self.granted_scopes) is not tuple or
                self.granted_scopes != (_READ_SCOPE,)):
            raise PermissionError("Exige exclusivamente o escopo de leitura de eventos")
        if (not isinstance(self.expires_at, datetime) or
                self.expires_at.tzinfo is None or
                self.expires_at.utcoffset() is None):
            raise ValueError("Credencial sem expiração com fuso")
        if (type(self.bearer_token) is not str or
                not 20 <= len(self.bearer_token) <= 8192 or
                any(c.isspace() or ord(c) < 33 or ord(c) > 126
                    for c in self.bearer_token)):
            raise ValueError("Token de fornecedor inválido")
        if any(type(flag) is not bool for flag in (
                self.clinic_consented_upstream,
                self.operator_authorized_upstream, self.integration_paused,
                self.fixture_only)):
            raise ValueError("Estado de autorização inválido")


def read_scoped_google_busy(*, grant: ClinicGoogleReadGrant,
                            clinic_id: str, scope: CalendarScope,
                            period_start: datetime, period_end: datetime,
                            now: datetime, page_loader: Callable | None = None,
                            calendar_timezone: str = "America/Sao_Paulo") -> GoogleBusySnapshot:
    """Perform one officially-shaped Google read, or deny without transport.

    Caller obtains the OAuth token from an independent secret store and must
    verify actual permissions and binding outside this function. The returned
    GoogleBusySnapshot is *busy evidence only*, not an appointment offer.
    """
    if not isinstance(grant, ClinicGoogleReadGrant):
        raise TypeError("Credencial por clínica obrigatória")
    if not isinstance(scope, CalendarScope):
        raise TypeError("Escopo profissional/unidade obrigatório")
    if not isinstance(clinic_id, str) or clinic_id != grant.clinic_id:
        raise PermissionError("Credencial não pertence à clínica")
    if (not grant.clinic_consented_upstream or
            not grant.operator_authorized_upstream or grant.integration_paused):
        raise PermissionError("Autorização da clínica incompleta ou pausada")
    if scope.calendar_id not in grant.calendar_ids:
        raise PermissionError("Agenda fora dos recursos autorizados")
    if (scope.calendar_id, scope.professional_id, scope.unit_id) not in {
            (bound.calendar_id, bound.professional_id, bound.unit_id)
            for bound in grant.calendar_scopes
    }:
        raise PermissionError("Profissional ou unidade não autorizados para esta agenda")
    if (not isinstance(now, datetime) or now.tzinfo is None or
            now.utcoffset() is None):
        raise ValueError("Relógio inválido")
    if now + timedelta(minutes=2) >= grant.expires_at:
        raise PermissionError("Credencial vencida ou perto de vencer")
    if grant.fixture_only and page_loader is None:
        raise PermissionError(
            "Credencial de testes não pode usar transporte Google externo")
    # A single transport read must be bounded: token has a limited lifetime
    # and provider cursor pagination is separately bounded in google_readonly.
    if (not isinstance(period_start, datetime) or
            not isinstance(period_end, datetime) or
            period_start.tzinfo is None or period_end.tzinfo is None or
            period_start.utcoffset() is None or period_end.utcoffset() is None or
            period_start >= period_end or
            period_end - period_start > timedelta(days=46) or
            period_end <= now):
        raise ValueError("Janela de disponibilidade inválida")
    return fetch_google_busy_snapshot(
        calendar_id=scope.calendar_id,
        professional_id=scope.professional_id, unit_id=scope.unit_id,
        period_start=period_start, period_end=period_end,
        bearer_token=grant.bearer_token,
        calendar_timezone=calendar_timezone, fetched_at=now,
        page_loader=page_loader, max_pages=20,
    )
