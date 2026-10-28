"""Fluxo de agendamento *offline* do Assistente NEXUS.

Componente experimental e independente do motor v0.9. Não contém endpoints de
produção, integrações externas nem envia mensagens. A execução fica totalmente
em memória. Lock serializa respostas concorrentes dentro de um ÚNICO processo;
para produção, substitua por transações duráveis/locks distribuídos e revalidação
na origem (Google Calendar etag/If-Match + política de compensação).
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from threading import RLock
from typing import Iterable

from .rules import (
    Appointment,
    OfferRequest,
    Practitioner,
    ServiceProfile,
    Slot,
    _ensure_aware,
    available_options,
    evaluate_slot,
    format_options_message,
)


@dataclass(frozen=True)
class ClientPreference:
    patient_token: str
    service_id: str
    contact_authorized: bool
    waiting_for_new_appointment: bool = False
    first_visit: bool = False
    allowed_professional_ids: frozenset[str] = frozenset()
    allowed_unit_ids: frozenset[str] = frozenset()
    not_before: datetime | None = None
    not_after: datetime | None = None

    def __post_init__(self) -> None:
        if not self.patient_token or not self.service_id:
            raise ValueError("Paciente e serviço são obrigatórios")
        if self.not_before is not None:
            _ensure_aware(self.not_before)
        if self.not_after is not None:
            _ensure_aware(self.not_after)
        if self.not_before and self.not_after and self.not_before > self.not_after:
            raise ValueError("Preferência de período inválida")

    def request(self) -> OfferRequest:
        return OfferRequest(
            self.service_id, self.patient_token, self.contact_authorized,
            self.first_visit, self.allowed_professional_ids,
            self.allowed_unit_ids, self.not_before, self.not_after,
        )


@dataclass(frozen=True)
class Booking:
    booking_id: str
    patient_token: str
    service_id: str
    slot_id: str
    status: str = "confirmed"  # confirmed / pending_cancel / cancelled


@dataclass
class Offer:
    offer_id: str
    patient_token: str
    option_ids: tuple[str, ...]
    slot_snapshots: dict[str, Slot]
    created_at: datetime
    expires_at: datetime
    original_booking_id: str | None
    original_slot_id: str | None
    status: str = "pending"  # pending / awaiting_external / accepted / declined / expired / stale
    selected_slot_id: str | None = None
    resulting_booking_id: str | None = None
    freed_slot_id: str | None = None
    initiator: str = "nexus"  # nexus / patient; assigned by trusted application code


@dataclass(frozen=True)
class Decision:
    status: str
    reason: str
    booking_id: str | None = None
    selected_slot_id: str | None = None
    freed_slot_id: str | None = None


@dataclass(frozen=True)
class AuditEntry:
    at: datetime
    event: str
    patient_token: str
    booking_id: str | None = None
    slot_id: str | None = None


class SimulatedAgenda:
    """Núcleo offline para testar aceites, cancelamentos e efeito cascata.

    IDs são pseudônimos fictícios. Este protótipo aceita UM agendamento ativo por
    paciente (restrição de segurança desta demo, não do produto futuro).
    """

    def __init__(
        self,
        services: Iterable[ServiceProfile],
        practitioners: Iterable[Practitioner],
        slots: Iterable[Slot],
        patients: Iterable[ClientPreference],
        bookings: Iterable[Booking] = (),
        external_blockers: Iterable[Appointment] = (),
    ) -> None:
        self.lock = RLock()
        self.services = self._unique(services, "service_id")
        self.practitioners = self._unique(practitioners, "professional_id")
        self.slots = self._unique(slots, "slot_id")
        self.patients = self._unique(patients, "patient_token")
        self.bookings = self._unique(bookings, "booking_id")
        self.external_blockers = self._unique(external_blockers, "appointment_id")
        # Internal reservations awaiting external confirmation. These survive
        # external snapshot refreshes and are never included in patient briefing.
        self.internal_holds: dict[str, Appointment] = {}
        self._validate_external_blockers(self.external_blockers.values())
        self.offers: dict[str, Offer] = {}
        self.attempted: set[tuple[str, str]] = set()
        self.audit: list[AuditEntry] = []
        self._offer_sequence = 0
        self._booking_sequence = 0
        for slot in self.slots.values():
            if slot.service_id not in self.services or slot.professional_id not in self.practitioners:
                raise ValueError("Vaga referencia serviço ou profissional desconhecido")
        for booking in self.bookings.values():
            self._validate_booking(booking)
        self._validate_initial_no_conflicts()

    @staticmethod
    def _unique(items, key):
        result = {}
        for item in items:
            identifier = getattr(item, key)
            if not identifier or identifier in result:
                raise ValueError("ID ausente ou repetido")
            result[identifier] = item
        return result

    def _validate_booking(self, booking: Booking) -> None:
        if booking.patient_token not in self.patients:
            raise ValueError("Agendamento sem paciente cadastrado")
        if booking.slot_id not in self.slots:
            raise ValueError("Agendamento sem vaga de referência")
        if booking.service_id != self.slots[booking.slot_id].service_id:
            raise ValueError("Agendamento e serviço incompatíveis")
        if self.patients[booking.patient_token].service_id != booking.service_id:
            raise ValueError("Paciente e serviço incompatíveis")
        if booking.status not in {"confirmed", "pending_cancel", "cancelled"}:
            raise ValueError("Status de agendamento inválido")

    def _validate_external_blockers(self, blockers: Iterable[Appointment]) -> None:
        for block in blockers:
            if block.professional_id not in self.practitioners:
                raise ValueError("Bloqueio externo aponta para profissional desconhecido")

    def replace_external_blockers(self, blockers: Iterable[Appointment], *, now: datetime) -> None:
        """Simula atualização do calendário externo antes de um aceite."""
        _ensure_aware(now)
        with self.lock:
            current = self._unique(blockers, "appointment_id")
            self._validate_external_blockers(current.values())
            self.external_blockers = current
            self.audit.append(AuditEntry(now, "bloqueios_externos_atualizados", "sistema"))

    def _validate_initial_no_conflicts(self) -> None:
        active = [b for b in self.bookings.values() if b.status != "cancelled"]
        if len({b.patient_token for b in active}) != len(active):
            raise ValueError("Nesta demonstração um paciente só pode ter uma marcação ativa")
        for i, left in enumerate(active):
            slot = self.slots[left.slot_id]
            service = self.services[left.service_id]
            req = self.patients[left.patient_token].request()
            # A agenda pode conter paciente sem opt-in para novas ofertas: a
            # validação inicial não depende do consentimento de contato.
            req = replace(req, contact_authorized=True)
            others = [self._as_appointment(b) for b in active if b.booking_id != left.booking_id]
            others.extend(self.external_blockers.values())
            decision = evaluate_slot(req, replace(service, requires_human_approval=False,
                                                  minimum_notice_minutes=0),
                                     self.practitioners[slot.professional_id], slot,
                                     others, now=slot.start)
            if not decision.permitted:
                raise ValueError(f"Agendamento inicial inválido: {decision.reason}")

    def _as_appointment(self, booking: Booking) -> Appointment:
        slot = self.slots[booking.slot_id]
        service = self.services[booking.service_id]
        return Appointment(
            booking.booking_id, booking.patient_token, slot.professional_id,
            slot.unit_id, slot.start, slot.start + timedelta(minutes=service.duration_minutes),
            slot.resource_ids, service.buffer_before_minutes, service.buffer_after_minutes,
            booking.status,
        )

    def _existing(self) -> list[Appointment]:
        return ([self._as_appointment(b) for b in self.bookings.values()
                 if b.status != "cancelled"]
                + list(self.external_blockers.values())
                + list(self.internal_holds.values()))

    def _active_booking(self, patient_token: str) -> Booking | None:
        active = [b for b in self.bookings.values() if b.patient_token == patient_token
                  and b.status != "cancelled"]
        if len(active) > 1:
            raise RuntimeError("Agenda inconsistente: agendamentos ativos repetidos")
        return active[0] if active else None

    def _already_advanced(self, booking_id: str) -> bool:
        # The audit is stored with the booking in DurableAgenda's transaction.
        # Existing snapshots already have these events: no reset on upgrade or restart.
        return any(entry.booking_id == booking_id and
                   entry.event == "antecipacao_confirmada" for entry in self.audit)

    def _eligible_slots(self, patient_token: str, *, now: datetime,
                        initiator: str = "nexus") -> list[Slot]:
        if initiator not in {"nexus", "patient"}:
            raise ValueError("Origem da solicitação inválida")
        profile = self.patients[patient_token]
        # Avoid sending another menu while a prior click is under review.
        if any(h.patient_token == patient_token for h in self.internal_holds.values()):
            return []
        current = self._active_booking(patient_token)
        if not current and not profile.waiting_for_new_appointment:
            return []
        if current and current.status == "pending_cancel":
            return []
        if current and initiator == "nexus" and self._already_advanced(current.booking_id):
            return []
        service = self.services[profile.service_id]
        options = available_options(
            profile.request(), service, self.practitioners,
            self.slots.values(), self._existing(), now=now,
        )
        if current and initiator == "nexus":
            current_slot = self.slots[current.slot_id]
            # Antecipar, nunca adiar silenciosamente nem trocar serviço.
            options = [s for s in options if s.start < current_slot.start]
        return options

    def available_for(self, patient_token: str, *, now: datetime) -> tuple[Slot, ...]:
        _ensure_aware(now)
        with self.lock:
            return tuple(self._eligible_slots(patient_token, now=now))

    def create_offer(self, patient_token: str, *, now: datetime,
                     ttl_minutes: int = 20, require_slot_id: str | None = None,
                     initiator: str = "nexus", single_slot: bool = False) -> Offer | None:
        """Prepara uma oferta. NÃO envia mensagem nem bloqueia vaga externa."""
        _ensure_aware(now)
        if initiator not in {"nexus", "patient"}:
            raise ValueError("Origem da solicitação inválida")
        if single_slot and require_slot_id is None:
            raise ValueError("Oferta única exige vaga definida")
        if ttl_minutes <= 0:
            raise ValueError("Prazo da oferta precisa ser positivo")
        with self.lock:
            current = self._active_booking(patient_token)
            if current and initiator == "nexus" and self._already_advanced(current.booking_id):
                return None
            for offer in self.offers.values():
                if offer.patient_token == patient_token and offer.status == "pending":
                    if now >= offer.expires_at:
                        offer.status = "expired"
                        self.audit.append(AuditEntry(now, "oferta_expirada", patient_token))
                    else:
                        # Never reuse a patient's requested menu as an unsolicited
                        # cascade offer, or widen an offer already presented.
                        if offer.initiator != initiator:
                            return None
                        if single_slot and offer.option_ids != (require_slot_id,):
                            return None
                        if require_slot_id is None or require_slot_id in offer.option_ids:
                            return offer
                        return None
            choices = self._eligible_slots(patient_token, now=now, initiator=initiator)
            if require_slot_id is not None and require_slot_id not in {s.slot_id for s in choices}:
                return None
            if not choices:
                return None
            if single_slot:
                choices = [slot for slot in choices if slot.slot_id == require_slot_id]
            active = self._active_booking(patient_token)
            self._offer_sequence += 1
            offer = Offer(
                f"oferta-{self._offer_sequence}", patient_token,
                tuple(s.slot_id for s in choices), {s.slot_id: s for s in choices},
                now, now + timedelta(minutes=ttl_minutes),
                active.booking_id if active else None, active.slot_id if active else None,
                initiator=initiator,
            )
            self.offers[offer.offer_id] = offer
            self.audit.append(AuditEntry(now, "oferta_preparada", patient_token))
            return offer

    def create_patient_requested_offer(self, patient_token: str, *, now: datetime,
                                       ttl_minutes: int = 20) -> Offer | None:
        """Trusted local entry point after an explicit request by this patient.

        Not an HTTP permission or a field patients may set to bypass policy.
        The adapter must authenticate the patient and establish their intent.
        Existing consent, availability and human-approval rules still apply.
        """
        return self.create_offer(patient_token, now=now, ttl_minutes=ttl_minutes,
                                 initiator="patient")

    def offer_message(self, offer_id: str, *, timezone: str = "America/Sao_Paulo") -> str:
        with self.lock:
            offer = self.offers[offer_id]
            return format_options_message((offer.slot_snapshots[x] for x in offer.option_ids),
                                          timezone=timezone)

    def respond(self, offer_id: str, selected_slot_id: str | None, *, now: datetime) -> Decision:
        """Aceitação explícita com revalidação atômica SOMENTE em memória.

        selected_slot_id=None equivale a recusa. Aceites duplicados são
        idempotentes. Uma vaga oferecida a duas pessoas só pode ser ocupada por
        uma delas no mesmo processo. O calendário externo não é alterado.
        """
        _ensure_aware(now)
        with self.lock:
            offer = self.offers[offer_id]
            if offer.status == "accepted":
                if selected_slot_id == offer.selected_slot_id:
                    return Decision("already_confirmed", "aceite_duplicado_ignorado",
                                    offer.resulting_booking_id, offer.selected_slot_id,
                                    offer.freed_slot_id)
                return Decision("rejected", "oferta_ja_processada")
            if offer.status != "pending":
                return Decision("rejected", f"oferta_{offer.status}")
            if now >= offer.expires_at:
                offer.status = "expired"
                self.audit.append(AuditEntry(now, "oferta_expirada", offer.patient_token))
                return Decision("rejected", "oferta_expirada")
            if selected_slot_id is None:
                offer.status = "declined"
                self.audit.append(AuditEntry(now, "oferta_recusada", offer.patient_token))
                return Decision("declined", "paciente_recusou")
            if selected_slot_id not in offer.option_ids:
                return Decision("rejected", "opcao_nao_oferecida")
            current = self._active_booking(offer.patient_token)
            if (current.booking_id if current else None) != offer.original_booking_id or (
                current.slot_id if current else None
            ) != offer.original_slot_id:
                offer.status = "stale"
                return Decision("rejected", "agendamento_original_alterado")
            if self.slots.get(selected_slot_id) != offer.slot_snapshots[selected_slot_id]:
                offer.status = "stale"
                return Decision("rejected", "vaga_alterada_desde_oferta")
            if selected_slot_id not in {
                slot.slot_id for slot in self._eligible_slots(
                    offer.patient_token, now=now, initiator=offer.initiator)
            }:
                offer.status = "stale"
                self.audit.append(AuditEntry(now, "oferta_invalidada", offer.patient_token,
                                             slot_id=selected_slot_id))
                return Decision("rejected", "vaga_indisponivel_ao_confirmar")
            if current:
                freed = current.slot_id
                self.bookings[current.booking_id] = replace(current, slot_id=selected_slot_id)
                booking_id = current.booking_id
                event = ("antecipacao_confirmada" if offer.initiator == "nexus"
                         else "remarcacao_solicitada_paciente_confirmada")
            else:
                self._booking_sequence += 1
                booking_id = f"novo-{self._booking_sequence}"
                while booking_id in self.bookings:
                    self._booking_sequence += 1
                    booking_id = f"novo-{self._booking_sequence}"
                profile = self.patients[offer.patient_token]
                self.bookings[booking_id] = Booking(
                    booking_id, offer.patient_token, profile.service_id, selected_slot_id,
                )
                self.patients[profile.patient_token] = replace(
                    profile, waiting_for_new_appointment=False,
                )
                freed = None
                event = "novo_agendamento_confirmado"
            offer.status = "accepted"
            offer.selected_slot_id = selected_slot_id
            offer.resulting_booking_id = booking_id
            offer.freed_slot_id = freed
            self.audit.append(AuditEntry(now, event, offer.patient_token,
                                         booking_id, selected_slot_id))
            if freed:
                release_event = ("vaga_liberada_por_antecipacao" if offer.initiator == "nexus"
                                 else "vaga_liberada_por_remarcacao_solicitada")
                self.audit.append(AuditEntry(now, release_event,
                                             offer.patient_token, booking_id, freed))
            return Decision("confirmed", event, booking_id, selected_slot_id, freed)

    def mark_cancel_pending(self, booking_id: str, *, now: datetime) -> None:
        _ensure_aware(now)
        with self.lock:
            booking = self.bookings[booking_id]
            if booking.status != "confirmed":
                raise ValueError("Somente agendamento confirmado pode iniciar cancelamento")
            self.bookings[booking_id] = replace(booking, status="pending_cancel")
            self.audit.append(AuditEntry(now, "cancelamento_pendente", booking.patient_token,
                                         booking_id, booking.slot_id))

    def confirm_cancel(self, booking_id: str, *, now: datetime) -> str:
        _ensure_aware(now)
        with self.lock:
            booking = self.bookings[booking_id]
            if booking.status == "cancelled":
                return booking.slot_id
            if booking.status not in {"confirmed", "pending_cancel"}:
                raise ValueError("Status de cancelamento inválido")
            self.bookings[booking_id] = replace(booking, status="cancelled")
            self.audit.append(AuditEntry(now, "cancelamento_confirmado", booking.patient_token,
                                         booking_id, booking.slot_id))
            return booking.slot_id

    def replace_slot_snapshot(self, slot: Slot, *, now: datetime) -> None:
        """Simula nova leitura: qualquer diferença invalida aceite anterior."""
        _ensure_aware(now)
        with self.lock:
            if slot.slot_id not in self.slots:
                raise ValueError("Vaga desconhecida")
            old = self.slots[slot.slot_id]
            if slot.service_id != old.service_id:
                raise ValueError("Não pode mudar tipo de serviço de uma vaga")
            self.slots[slot.slot_id] = slot
            self.audit.append(AuditEntry(now, "snapshot_de_vaga_atualizado", "sistema",
                                         slot_id=slot.slot_id))

    def next_offer_for_vacancy(self, slot_id: str, *, now: datetime,
                               allow_advancements: bool = True,
                               waiting_list_first: bool = False,
                               single_slot: bool = False,
                               ttl_minutes: int = 20) -> Offer | None:
        """Seleciona UM candidato compatível, sem disparar comunicação.

        single_slot restringe o convite à vaga que iniciou a seleção.
        waiting_list_first prioriza quem aguarda nova consulta, depois de
        verificar consentimento e compatibilidade; não altera ofertas pendentes.
        ttl_minutes vale para novas ofertas; não renova o prazo das existentes.
        """
        _ensure_aware(now)
        if type(waiting_list_first) is not bool:
            raise TypeError('Explicit waitlist priority flag required')
        if type(ttl_minutes) is not int or ttl_minutes <= 0:
            raise ValueError('Offer lifetime must be a positive integer in minutes')
        with self.lock:
            if slot_id not in self.slots:
                raise KeyError(slot_id)
            target = self.slots[slot_id]
            candidates = []
            for patient_token, preference in self.patients.items():
                if preference.service_id != target.service_id or not preference.contact_authorized:
                    continue
                if (slot_id, patient_token) in self.attempted:
                    continue
                current = self._active_booking(patient_token)
                if current is not None and not allow_advancements:
                    continue
                if current is None and not preference.waiting_for_new_appointment:
                    continue
                if current and (current.status != "confirmed" or
                                self.slots[current.slot_id].start <= target.start):
                    continue
                options = self._eligible_slots(patient_token, now=now)
                if slot_id in {slot.slot_id for slot in options}:
                    # Preserve the legacy ordering unless the caller opts in.
                    # Eligibility above always takes precedence over priority.
                    group = int(current is not None) if waiting_list_first else int(current is None)
                    priority = (group, self.slots[current.slot_id].start if current else target.start,
                                patient_token)
                    candidates.append((priority, patient_token))
            for _, patient_token in sorted(candidates):
                offer = self.create_offer(patient_token, now=now, require_slot_id=slot_id,
                                          single_slot=single_slot, ttl_minutes=ttl_minutes)
                if offer is not None:
                    self.attempted.add((slot_id, patient_token))
                    return offer
            return None

    def active_count(self) -> int:
        with self.lock:
            return sum(1 for x in self.bookings.values() if x.status != "cancelled")
