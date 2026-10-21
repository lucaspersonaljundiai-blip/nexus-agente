"""Barreira de sincronização Google SOMENTE LEITURA para piloto local fictício.

Uma rodada consulta TODOS os calendários configurados, verifica a abrangência
TOTAL das vagas futuras e só então substitui os bloqueios Google de uma clínica
em uma única transação durável. Falha parcial => rollback; jamais inferir vagas.

Não faz OAuth, não cria vagas, não escreve eventos e NÃO autoriza agendamento real.
O chamador fornece uma função leitora confiável: (scope, now) -> GoogleBusySnapshot.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Callable, Iterable

from .durable_agenda import DurableAgenda
from .google_readonly import CalendarReadOnlyError, GoogleBusySnapshot
from .rules import Appointment, _ensure_aware


@dataclass(frozen=True)
class CalendarScope:
    calendar_id: str
    professional_id: str
    unit_id: str

    def __post_init__(self):
        if not all(isinstance(x, str) and x.strip() and len(x) <= 512 for x in
                   (self.calendar_id, self.professional_id, self.unit_id)) or \
           self.calendar_id.lower() in {'primary', 'personal', 'principal', 'default'}:
            raise ValueError('Identificação de calendário/profissional/unidade inválida')


@dataclass(frozen=True)
class RefreshSummary:
    calendars_checked: int
    blockers_loaded: int
    future_slots_covered: int
    # Metadados não identificam pacientes, títulos ou descrições de eventos.
    fingerprints: tuple[str, ...]
    demo_only: bool = True
    calendar_writes: int = 0


class GoogleReadOnlyGate:
    """Callable `refresh(now)` para o piloto local de uma única clínica.

    * Todos os pares (profissional, unidade) das vagas precisam estar mapeados.
    * Uma falha em QUALQUER calendário não altera a fotografia anterior.
    * Entradas externas não Google (ICS/manual) são preservadas.
    * O mesmo SQLite usado pela cascata garante commit/rollback atômico.
    * O token nunca é passado pela API: a função leitora é injetada pelo servidor.
    """

    def __init__(self, agenda: DurableAgenda, scopes: Iterable[CalendarScope],
                 reader: Callable[[CalendarScope, datetime], GoogleBusySnapshot], *,
                 max_age: timedelta = timedelta(minutes=2),
                 max_future_skew: timedelta = timedelta(seconds=30),
                 min_fetched_at: datetime | None = None):
        if not isinstance(agenda, DurableAgenda):
            raise TypeError('Exigir agenda durável local')
        if not callable(reader):
            raise TypeError('Exigir leitor confiável')
        self.agenda, self.reader, self.max_age = agenda, reader, max_age
        self.max_future_skew = max_future_skew
        if min_fetched_at is not None:
            _ensure_aware(min_fetched_at)
        self.min_fetched_at = min_fetched_at
        self.scopes = tuple(scopes)
        if any(not isinstance(s, CalendarScope) for s in self.scopes):
            raise ValueError('Escopo de calendário inválido')
        if not self.scopes:
            raise ValueError('Nenhum calendário de testes configurado')
        pairs = [(s.professional_id, s.unit_id) for s in self.scopes]
        calendars = [s.calendar_id for s in self.scopes]
        if len(set(pairs)) != len(pairs) or len(set(calendars)) != len(calendars):
            raise ValueError('Escopos de calendários ambíguos ou duplicados')
        if not isinstance(max_age, timedelta) or not timedelta(0) < max_age <= timedelta(minutes=5):
            raise ValueError('Janela de validade do calendário inválida')
        if not isinstance(max_future_skew, timedelta) or not timedelta(0) <= max_future_skew <= timedelta(seconds=30):
            raise ValueError('Tolerância de relógio inválida')

    def __call__(self, now: datetime) -> RefreshSummary:
        _ensure_aware(now)
        # A transação também serializa contra confirmação concorrente local.
        with self.agenda.lock:
            actual = {(slot.professional_id, slot.unit_id) for slot in self.agenda.slots.values()}
            declared = {(s.professional_id, s.unit_id) for s in self.scopes}
            if declared != actual:
                raise CalendarReadOnlyError('Cobertura incompleta ou inesperada de profissionais/unidades')
            for slot in self.agenda.slots.values():
                if slot.professional_id not in self.agenda.practitioners:
                    raise CalendarReadOnlyError('Profissional não cadastrado')

            snapshots: list[GoogleBusySnapshot] = []
            future_slots = [s for s in self.agenda.slots.values() if s.end > now]
            for scope in self.scopes:
                try:
                    snap = self.reader(scope, now)
                except CalendarReadOnlyError:
                    raise
                except Exception:
                    # Não expor token, corpo ou URL da exceção do transporte.
                    raise CalendarReadOnlyError('Leitura incompleta da agenda de testes') from None
                if not isinstance(snap, GoogleBusySnapshot):
                    raise CalendarReadOnlyError('Resposta inválida do leitor de calendário')
                if (snap.calendar_id, snap.professional_id, snap.unit_id) != (
                    scope.calendar_id, scope.professional_id, scope.unit_id):
                    raise CalendarReadOnlyError('Resposta de outro calendário ou unidade')
                # Leituras HTTP concluídas após o instante de início da requisição
                # têm carimbo ligeiramente futuro em relação a `now`.
                try:
                    _ensure_aware(snap.fetched_at)
                    _ensure_aware(snap.period_start)
                    _ensure_aware(snap.period_end)
                    age = now - snap.fetched_at
                except (ValueError, TypeError, AttributeError):
                    raise CalendarReadOnlyError('Carimbo de data inválido no calendário') from None
                if not -self.max_future_skew <= age <= self.max_age:
                    raise CalendarReadOnlyError('Fotografia de agenda expirou ou tem relógio inválido')
                if self.min_fetched_at is not None and snap.fetched_at < self.min_fetched_at:
                    raise CalendarReadOnlyError('Releitura anterior à suspensão operacional')
                relevant = [slot for slot in future_slots if
                            (slot.professional_id, slot.unit_id) ==
                            (scope.professional_id, scope.unit_id)]
                if any(not snap.covers(slot.start, slot.end) for slot in relevant):
                    raise CalendarReadOnlyError('Agenda não cobre todas as vagas futuras')
                if any((b.professional_id, b.unit_id) !=
                       (scope.professional_id, scope.unit_id) or
                       not b.appointment_id.startswith('google:') or
                       b.status != 'confirmed' for b in snap.blockers):
                    raise CalendarReadOnlyError('Bloqueio de calendário fora do escopo')
                snapshots.append(snap)

            seen = set()
            fresh_blockers: list[Appointment] = []
            for snap in snapshots:
                for b in snap.blockers:
                    if b.appointment_id in seen:
                        raise CalendarReadOnlyError('Identificador de evento Google repetido')
                    seen.add(b.appointment_id)
                    fresh_blockers.append(b)
            # Não descartar bloqueios previamente carregados de outras fontes.
            retained = [b for b in self.agenda.external_blockers.values()
                        if not b.appointment_id.startswith('google:')]
            if set(b.appointment_id for b in retained) & seen:
                raise CalendarReadOnlyError('Identificador externo duplicado')
            self.agenda.replace_external_blockers([*retained, *fresh_blockers], now=now)
            return RefreshSummary(len(snapshots), len(fresh_blockers),
                                  len(future_slots), tuple(s.fingerprint for s in snapshots))


@dataclass(frozen=True)
class GoogleReadOnlyRefresh:
    """Explicitly typed reader. Safety resumes never accept an arbitrary lambda."""
    scopes: tuple[CalendarScope, ...]
    reader: Callable[[CalendarScope, datetime], GoogleBusySnapshot]
    max_age: timedelta

    def __call__(self, agenda: DurableAgenda, now: datetime) -> RefreshSummary:
        return GoogleReadOnlyGate(agenda, self.scopes, self.reader,
                                  max_age=self.max_age)(now)

    def for_resume(self, agenda: DurableAgenda, now: datetime,
                   *, paused_since: datetime) -> RefreshSummary:
        """Require complete read with timestamps not predating the pause."""
        return GoogleReadOnlyGate(agenda, self.scopes, self.reader,
                    max_age=self.max_age, min_fetched_at=paused_since)(now)


def make_scheduling_refresh(scopes, reader, *, max_age=timedelta(minutes=2)):
    """Configura a releitura segura; exige reconferência em safety_resume."""
    configured = tuple(scopes)
    if not configured:
        raise ValueError('Exigir calendário configurado')
    if not callable(reader):
        raise TypeError('Exigir leitor de calendário')
    return GoogleReadOnlyRefresh(configured, reader, max_age)
