"""Indicadores do Assistente NEXUS (offline, sem dados pessoais).

Contabiliza eventos operacionais, não receita ou lucro realizado. O painel não
lê agendas diretamente. Em produção, eventos precisam de persistência, tenant
isolado, proveniência confiável, preço contratual e trilhas de auditoria.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Iterable

EVENT_TYPES = frozenset({
    "cancel_confirmed", "offer_prepared", "offer_declined", "offer_expired",
    "advance_confirmed", "new_booking_confirmed", "human_escalation",
})
ORIGINS = frozenset({"cancelamento", "cascata", "vaga_preexistente"})
SLOT_STATES = frozenset({"livre", "ocupado", "bloqueado"})


def _aware(date: datetime) -> None:
    if not isinstance(date, datetime) or date.tzinfo is None or date.utcoffset() is None:
        raise ValueError("Data deve conter fuso horário")


def _money(value: str | Decimal | None) -> Decimal | None:
    if value is None:
        return None
    try:
        amount = Decimal(value)
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValueError("Valor monetário inválido") from exc
    if not amount.is_finite() or amount < 0:
        raise ValueError("Valor monetário inválido")
    return amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class OperationalEvent:
    event_id: str
    clinic_id: str
    occurred_at: datetime
    kind: str
    specialty: str
    booking_ref: str | None = None
    origin: str | None = None
    value_brl: str | Decimal | None = None

    def __post_init__(self):
        _aware(self.occurred_at)
        if not self.event_id or not self.clinic_id or not self.specialty:
            raise ValueError("Identificação do evento incompleta")
        if self.kind not in EVENT_TYPES:
            raise ValueError("Tipo de evento inválido")
        if self.kind == "new_booking_confirmed":
            if not self.booking_ref or self.origin not in ORIGINS:
                raise ValueError("Novo encaixe exige ID e origem")
        elif self.origin is not None or self.value_brl is not None:
            raise ValueError("Origem e valor só valem para novo agendamento")
        _money(self.value_brl)


@dataclass(frozen=True)
class SlotState:
    slot_id: str
    clinic_id: str
    start: datetime
    specialty: str
    state: str

    def __post_init__(self):
        _aware(self.start)
        if not self.slot_id or not self.clinic_id or not self.specialty:
            raise ValueError("Vaga sem identificação")
        if self.state not in SLOT_STATES:
            raise ValueError("Estado de vaga inválido")


def build_report(events: Iterable[OperationalEvent], slots: Iterable[SlotState],
                 *, clinic_id: str | None = None,
                 start: datetime | None = None, end: datetime | None = None,
                 specialty: str | None = None) -> dict:
    """Intervalo [start, end); cruzamento entre clínicas nunca é permitido em IDs.

    Novos agendamentos únicos contam uma vez, mesmo com eventos repetidos para
    o mesmo booking_ref. Sem preço válido, não se estima valor. Eventos do tipo
    antecipação NÃO entram em novos agendamentos ou potencial financeiro.
    """
    if start is not None:
        _aware(start)
    if end is not None:
        _aware(end)
    if start is not None and end is not None and start >= end:
        raise ValueError("Intervalo inválido")
    event_list = list(events)
    slot_list = list(slots)
    all_events_seen: set[tuple[str,str]] = set()
    for event in event_list:
        identity = event.clinic_id, event.event_id
        if identity in all_events_seen:
            raise ValueError("Evento repetido: origem precisa ser deduplicada")
        all_events_seen.add(identity)
    all_slots_seen: set[tuple[str,str]] = set()
    for slot in slot_list:
        identity = slot.clinic_id, slot.slot_id
        if identity in all_slots_seen:
            raise ValueError("Vaga repetida; exigir snapshot único")
        all_slots_seen.add(identity)

    def in_scope(clinic: str, day: datetime, specialty_name: str) -> bool:
        return ((clinic_id is None or clinic == clinic_id)
                and (specialty is None or specialty_name == specialty)
                and (start is None or day >= start)
                and (end is None or day < end))

    matched_events = [e for e in event_list if in_scope(e.clinic_id, e.occurred_at, e.specialty)]
    matched_slots = [s for s in slot_list if in_scope(s.clinic_id, s.start, s.specialty)]
    unique_new: dict[tuple[str, str], OperationalEvent] = {}
    for e in matched_events:
        if e.kind == "new_booking_confirmed":
            # Confirmed booking IDs are scoped per tenant, regardless of time window.
            key = (e.clinic_id, e.booking_ref)
            if key not in unique_new:
                unique_new[key] = e
    unique_advances: set[tuple[str, str]] = set()
    for e in matched_events:
        if e.kind == "advance_confirmed":
            unique_advances.add((e.clinic_id, e.booking_ref or e.event_id))
    kind_counts = Counter(e.kind for e in matched_events)
    state_counts = Counter(s.state for s in matched_slots)
    gross = sum((_money(e.value_brl) for e in unique_new.values() if e.value_brl is not None), Decimal(0))
    valued = sum(1 for e in unique_new.values() if e.value_brl is not None)
    recovered = sum(1 for e in unique_new.values() if e.origin in {"cancelamento", "cascata"})
    source_counts = Counter(e.origin for e in unique_new.values())

    timeline = defaultdict(lambda: dict(offers=0, advances=0, new=0))
    for e in matched_events:
        date = e.occurred_at.date().isoformat()
        if e.kind == "offer_prepared":
            timeline[date]["offers"] += 1
    for e in unique_new.values():
        timeline[e.occurred_at.date().isoformat()]["new"] += 1
    for e in matched_events:
        if e.kind == "advance_confirmed" and (e.clinic_id, e.booking_ref or e.event_id) in unique_advances:
            # A later duplicate for the same booking is not an additional advance.
            key = (e.clinic_id, e.booking_ref or e.event_id)
            if key in unique_advances:
                timeline[e.occurred_at.date().isoformat()]["advances"] += 1
                unique_advances.remove(key)
    timeline_rows = [dict(date=date, **counts) for date, counts in sorted(timeline.items())]
    return {
        "clinic_id": clinic_id or "todas", "specialty": specialty or "todas",
        "from": start.isoformat() if start else None,
        "until_exclusive": end.isoformat() if end else None,
        "new_bookings": len(unique_new),
        "recovered": recovered, "direct_or_preexisting": source_counts.get("vaga_preexistente", 0),
        "by_origin": {k: source_counts.get(k, 0) for k in sorted(ORIGINS)},
        "advances": len({(e.clinic_id, e.booking_ref or e.event_id) for e in matched_events if e.kind == "advance_confirmed"}),
        "cancellations": kind_counts["cancel_confirmed"],
        "offers_prepared": kind_counts["offer_prepared"],
        "offers_declined": kind_counts["offer_declined"],
        "offers_expired": kind_counts["offer_expired"],
        "human_escalations": kind_counts["human_escalation"],
        "free_slots": state_counts["livre"],
        "occupied_slots": state_counts["ocupado"],
        "blocked_slots": state_counts["bloqueado"],
        "slots_sampled": len(matched_slots),
        "potential_brl": str(gross.quantize(Decimal("0.01"))),
        "priced_new_bookings": valued,
        "without_price": len(unique_new) - valued,
        "timeline": timeline_rows,
        "demo_only": True,
        "notes": [
            "Dados simulados, sem valores ou agendamentos de pacientes reais.",
            "Antecipação não representa atendimento adicional e não entra no faturamento.",
            "Potencial bruto de novos agendamentos, não receita recebida nem lucro.",
            "Vagas livres representam um recorte fictício, não disponibilidade atual do Google.",
        ],
    }


def from_simulated_agenda(agenda, *, clinic_id: str, specialty: str,
                          value_brl: str | Decimal | None = None) -> tuple[list[OperationalEvent], list[SlotState]]:
    """Adapta o histórico real do SimulatedAgenda para o painel, sem nomes de pessoas.

    Não conta mensagens enviadas; oferta_preparada representa somente rascunho
    de convite. Origem de um novo encaixe é inferida pelo histórico de vagas
    liberadas: cancelamento ou remarcação em cascata; demais são preexistentes.
    """
    # A atribuição da origem é baseada na primeira liberação que antecede a reserva.
    freed_by: dict[str, tuple[str, datetime]] = {}
    events: list[OperationalEvent] = []
    for i, entry in enumerate(agenda.audit):
        if entry.event == "cancelamento_confirmado" and entry.slot_id:
            freed_by[entry.slot_id] = ("cancelamento", entry.at)
        elif entry.event in {"vaga_liberada_por_antecipacao",
                             "vaga_liberada_por_remarcacao_solicitada"} and entry.slot_id:
            freed_by[entry.slot_id] = ("cascata", entry.at)
        mapping = {
            "cancelamento_confirmado": "cancel_confirmed",
            "oferta_preparada": "offer_prepared",
            "oferta_recusada": "offer_declined",
            "oferta_expirada": "offer_expired",
            "antecipacao_confirmada": "advance_confirmed",
            "novo_agendamento_confirmado": "new_booking_confirmed",
        }
        kind = mapping.get(entry.event)
        if kind is None:
            continue
        origin = None
        if kind == "new_booking_confirmed":
            origin = freed_by.get(entry.slot_id, ("vaga_preexistente", None))[0]
        events.append(OperationalEvent(
            f"audit-{i}", clinic_id, entry.at, kind, specialty,
            booking_ref=entry.booking_id,
            origin=origin,
            value_brl=value_brl if kind == "new_booking_confirmed" else None,
        ))
    # Vagas sem marcação ativa: qualquer conflito bloqueia o rótulo "livre".
    from .rules import _overlap
    active = {b.slot_id for b in agenda.bookings.values() if b.status != "cancelled"}
    occupied_appointments = agenda._existing()
    slots = []
    for s in agenda.slots.values():
        profile = agenda.services[s.service_id]
        protected_start = s.start - timedelta(minutes=profile.buffer_before_minutes)
        protected_end = s.start + timedelta(minutes=profile.duration_minutes + profile.buffer_after_minutes)
        clashes = any(
            ((a.professional_id == s.professional_id) or
             (a.unit_id == s.unit_id and bool(a.resource_ids.intersection(profile.required_resources))))
            and _overlap(protected_start, protected_end,
                         a.start-timedelta(minutes=a.buffer_before_minutes),
                         a.end+timedelta(minutes=a.buffer_after_minutes))
            for a in occupied_appointments if a.status != "cancelled"
        )
        blocked = s.status != "available" or clashes or protected_end > s.end
        state = "ocupado" if s.slot_id in active else "bloqueado" if blocked else "livre"
        slots.append(SlotState(s.slot_id, clinic_id, s.start, specialty, state))
    return events, slots
