"""Consulta CONSERVADORA ao Google Calendar Events API (somente leitura).

O módulo não faz autenticação OAuth nem gera token. Recebe um bearer token de
provedor externo aprovado e só executa GET. O token nunca é armazenado em disco,
logs ou mensagens. Em qualquer resposta parcial/inválida falha FECHADO.

NUNCA transforme ausência de bloqueios em vagas automaticamente: só use as
vagas explicitamente configuradas e validadas pelo motor de regras NEXUS.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from hashlib import sha256
from json import loads, dumps
from typing import Any, Callable, Mapping
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, quote
from urllib.request import Request, build_opener, HTTPRedirectHandler
from zoneinfo import ZoneInfo

from .rules import Appointment, _ensure_aware


class CalendarReadOnlyError(ValueError):
    """Falha na leitura completa: nunca inferir horários livres."""


_PROVIDER_REASONS = frozenset({"accessNotConfigured", "insufficientPermissions", "forbidden",
    "notFound", "rateLimitExceeded", "userRateLimitExceeded", "quotaExceeded", "unknown"})


class CalendarProviderHTTPError(CalendarReadOnlyError):
    """Fixed diagnostic metadata only; never retain the provider exception."""
    def __init__(self, status, reason="unknown"):
        self.http_status = status if type(status) is int and (status in (400,401,403,404,429) or 500 <= status <= 599) else 0
        self.reason = reason if type(reason) is str and reason in _PROVIDER_REASONS else 'unknown'
        message = ('Redirecionamento de agenda recusado' if type(status) is int and status in (301,302,303,307,308)
                   else f'Google Agenda indisponível (HTTP {self.http_status})')
        super().__init__(message)


@dataclass(frozen=True)
class GoogleBusySnapshot:
    calendar_id: str
    professional_id: str
    unit_id: str
    period_start: datetime
    period_end: datetime
    fetched_at: datetime
    blockers: tuple[Appointment, ...]
    fingerprint: str

    def require_fresh(self, *, now: datetime, max_age: timedelta = timedelta(minutes=5)) -> None:
        _ensure_aware(now)
        if max_age <= timedelta(0) or not timedelta(0) <= now - self.fetched_at <= max_age:
            raise CalendarReadOnlyError("Snapshot expirado: reler agenda antes de agir")

    def covers(self, start: datetime, end: datetime) -> bool:
        _ensure_aware(start)
        _ensure_aware(end)
        return self.period_start <= start < end <= self.period_end


# Contrato para testes e hospedagem: (url, headers) -> JSON API decodificado.
PageLoader = Callable[[str, Mapping[str, str]], dict[str, Any]]


class _NoGoogleRedirect(HTTPRedirectHandler):
    """Block ALL redirects: never forward a provider bearer token to a new URL.

    urllib's default redirect handler can preserve user-supplied headers.
    With a bearer token, even a single redirected GET must be denied.
    Google provider readers must be explicitly configured with one endpoint.
    """

    def redirect_request(self, request, fp, code, msg, headers, newurl):
        return None


def _http_get_json(url: str, headers: Mapping[str, str]) -> dict[str, Any]:
    # Fixed external endpoint is the ONLY permitted target for this transport.
    # URL construction is internal; never accept a caller-controlled redirect.
    from urllib.parse import urlsplit
    parsed = urlsplit(url)
    if (parsed.scheme != "https" or parsed.hostname != "www.googleapis.com"
            or parsed.username is not None or parsed.password is not None
            or parsed.port not in (None, 443)
            or not parsed.path.startswith("/calendar/v3/calendars/")):
        raise CalendarReadOnlyError("Destino da agenda não autorizado")
    try:
        request = Request(url, headers=dict(headers), method="GET")
        opener = build_opener(_NoGoogleRedirect())
        with opener.open(request, timeout=15) as response:
            if getattr(response, "status", None) != 200:
                raise CalendarReadOnlyError("Resposta HTTP não integral")
            payload = response.read(3_000_001)
        if len(payload) > 3_000_000:
            raise CalendarReadOnlyError("Resposta da agenda excede limite")
        obj = loads(payload)
        if not isinstance(obj, dict):
            raise CalendarReadOnlyError("Resposta da agenda inválida")
        return obj
    except HTTPError as err:
        # Do not expose redirected URLs, error body, tokens or response headers.
        if err.code in (301, 302, 303, 307, 308):
            raise CalendarProviderHTTPError(err.code) from None
        reason = "unknown"
        try:
            # Bound error parsing; never return/log body, messages or arbitrary strings.
            raw = err.read(8193)
            data = loads(raw) if len(raw) <= 8192 else None
            entries = data.get('error', {}).get('errors', []) if type(data) is dict else []
            candidate = entries[0].get('reason') if type(entries) is list and entries and type(entries[0]) is dict else None
            if type(candidate) is str and candidate in _PROVIDER_REASONS:
                reason = candidate
        except Exception:
            pass
        raise CalendarProviderHTTPError(err.code, reason) from None
    except (URLError, TimeoutError, OSError, ValueError) as err:
        if isinstance(err, CalendarReadOnlyError):
            raise
        raise CalendarReadOnlyError("Não foi possível concluir leitura do Google Agenda") from None


def _aware_event_boundary(boundary: Any, zone: ZoneInfo) -> datetime:
    if not isinstance(boundary, dict):
        raise CalendarReadOnlyError("Evento sem horário válido")
    if "dateTime" in boundary:
        raw = boundary["dateTime"]
        if not isinstance(raw, str):
            raise CalendarReadOnlyError("Horário inválido")
        try:
            dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            _ensure_aware(dt)
            return dt
        except (ValueError, TypeError) as err:
            raise CalendarReadOnlyError("Horário sem fuso confiável") from err
    if "date" in boundary:
        raw = boundary["date"]
        if not isinstance(raw, str):
            raise CalendarReadOnlyError("Data inválida")
        try:
            parsed = date.fromisoformat(raw)
        except ValueError as err:
            raise CalendarReadOnlyError("Data inválida") from err
        return datetime.combine(parsed, time.min, tzinfo=zone)
    raise CalendarReadOnlyError("Evento sem limite temporal")


def _event_blocker(event: dict[str, Any], zone: ZoneInfo, *, calendar_id: str,
                   professional_id: str, unit_id: str) -> Appointment | None:
    # Identity must be valid EVEN for explicitly free/cancelled records.
    # Otherwise a non-blocking duplicate could silently hide a mid-read change.
    event_id = event.get("id")
    if not isinstance(event_id, str) or not event_id or len(event_id) > 2048:
        raise CalendarReadOnlyError("Evento sem identificador válido")
    # Cancelamentos e eventos explicitamente livres não bloqueiam.
    # Estados desconhecidos ficam ocupados por segurança.
    if event.get("status") == "cancelled" or event.get("transparency") == "transparent":
        return None
    start_field, end_field = event.get("start"), event.get("end")
    if not isinstance(start_field, dict) or not isinstance(end_field, dict):
        raise CalendarReadOnlyError("Evento sem início ou fim")
    if ("date" in start_field) != ("date" in end_field):
        raise CalendarReadOnlyError("Mistura de horário e dia inteiro")
    start = _aware_event_boundary(start_field, zone)
    end = _aware_event_boundary(end_field, zone)
    if not start < end:
        raise CalendarReadOnlyError("Evento com intervalo inválido")
    # Não conter nomes, títulos, descrições, emails nem dados clínicos.
    digest = sha256((calendar_id + "|" + event_id + "|" + start.isoformat()).encode()).hexdigest()[:28]
    return Appointment(
        appointment_id="google:" + digest,
        patient_token="bloqueio-google:" + digest,
        professional_id=professional_id,
        unit_id=unit_id,
        start=start,
        end=end,
        status="confirmed",
    )


def fetch_google_busy_snapshot(
    *, calendar_id: str, professional_id: str, unit_id: str,
    period_start: datetime, period_end: datetime, bearer_token: str,
    calendar_timezone: str = "America/Sao_Paulo",
    fetched_at: datetime | None = None, page_loader: PageLoader | None = None,
    max_pages: int = 50, max_events: int = 10_000,
) -> GoogleBusySnapshot:
    """Lê TODOS os eventos de período limitado, paginando ou falhando fechado.

    Consulta eventos expandidos (`singleEvents=true`), incluindo recorrências.
    Não cria, altera ou apaga compromissos. Token deve ter escopo SOMENTE leitura.
    Não pode ser usado como confirmação transacional de vaga em produção.
    """
    if not all(isinstance(v, str) and v.strip() for v in (
        calendar_id, professional_id, unit_id, bearer_token)):
        raise CalendarReadOnlyError("Calendário, IDs e autorização são obrigatórios")
    _ensure_aware(period_start)
    _ensure_aware(period_end)
    if not period_start < period_end:
        raise CalendarReadOnlyError("Período inválido")
    if period_end - period_start > timedelta(days=366):
        raise CalendarReadOnlyError("Janela muito grande")
    if type(max_pages) is not int or not 1 <= max_pages <= 100:
        raise CalendarReadOnlyError("Limite de páginas inválido")
    if type(max_events) is not int or not 1 <= max_events <= 100_000:
        raise CalendarReadOnlyError("Limite de eventos inválido")
    try:
        zone = ZoneInfo(calendar_timezone)
    except (KeyError, ValueError) as err:
        raise CalendarReadOnlyError("Fuso da clínica inválido") from err
    stamp = fetched_at or datetime.now(timezone.utc)
    _ensure_aware(stamp)
    loader = page_loader or _http_get_json
    base = "https://www.googleapis.com/calendar/v3/calendars/" + quote(calendar_id, safe="") + "/events"
    params: dict[str, str] = {
        "timeMin": period_start.isoformat(),
        "timeMax": period_end.isoformat(),
        "singleEvents": "true",
        "showDeleted": "false",
        "orderBy": "startTime",
        "maxResults": "2500",
        # Pedir campos mínimos: sem nome do paciente ou descrição do evento.
        "fields": "nextPageToken,items(id,status,transparency,start,end)",
    }
    seen_tokens: set[str] = set()
    # Track ALL source event identities, including explicitly free/cancelled.
    # A single ID with changing busy status, transparency or time is an
    # inconsistent read, even when the earlier implementation skipped one copy.
    source_events_by_id: dict[str, bytes] = {}
    blockers_by_id: dict[str, Appointment] = {}
    event_count = 0
    for _ in range(max_pages):
        url = base + "?" + urlencode(params)
        try:
            page = loader(url, {"Authorization": "Bearer " + bearer_token,
                                "Accept": "application/json"})
        except CalendarReadOnlyError:
            raise
        except Exception:
            raise CalendarReadOnlyError("Falha de transporte: leitura incompleta") from None
        if not isinstance(page, dict) or not isinstance(page.get("items"), list):
            raise CalendarReadOnlyError("Resposta incompleta do Google Agenda")
        if len(page["items"]) > 2500 or event_count + len(page["items"]) > max_events:
            raise CalendarReadOnlyError("Limite de eventos: leitura não confiável")
        event_count += len(page["items"])
        for event in page["items"]:
            if not isinstance(event, dict):
                raise CalendarReadOnlyError("Evento malformado")
            block = _event_blocker(event, zone, calendar_id=calendar_id,
                                   professional_id=professional_id, unit_id=unit_id)
            source_id = event["id"]
            # Hash only the minimal Google fields. Never persist patient titles,
            # descriptions or contacts, even when present in a test fixture.
            try:
                fingerprint = sha256(dumps([
                    event.get("status"), event.get("transparency"),
                    event.get("start"), event.get("end"),
                ], sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).digest()
            except (ValueError, TypeError):
                raise CalendarReadOnlyError("Campos de evento malformados") from None
            prior_source = source_events_by_id.get(source_id)
            if prior_source is not None and prior_source != fingerprint:
                raise CalendarReadOnlyError("Evento mudou durante a paginação")
            source_events_by_id[source_id] = fingerprint
            if block is None:
                continue
            prior = blockers_by_id.get(block.appointment_id)
            if prior is not None and prior != block:
                raise CalendarReadOnlyError("Evento duplicado conflitante")
            blockers_by_id[block.appointment_id] = block
        next_token = page.get("nextPageToken")
        if next_token is None:
            ordered = tuple(sorted(blockers_by_id.values(), key=lambda e: (e.start, e.appointment_id)))
            fingerprint = sha256("|".join(f"{b.appointment_id}:{b.start.isoformat()}:{b.end.isoformat()}" for b in ordered).encode()).hexdigest()
            return GoogleBusySnapshot(calendar_id, professional_id, unit_id, period_start,
                                      period_end, stamp, ordered, fingerprint)
        if (not isinstance(next_token, str) or not next_token or
                len(next_token) > 2048 or next_token in seen_tokens):
            raise CalendarReadOnlyError("Paginação inválida, leitura incompleta")
        seen_tokens.add(next_token)
        params["pageToken"] = next_token
    raise CalendarReadOnlyError("Limite de páginas: leitura incompleta")
