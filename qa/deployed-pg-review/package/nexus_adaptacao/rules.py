"""Regras genéricas de elegibilidade para agendas multiprofissionais.

Código aditivo, totalmente offline. Nunca envia mensagens, lê Google Agenda
ou grava eventos. O motor v0.9 continua sendo a fonte da verdade quando integrado.
"""

from __future__ import annotations
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Iterable
from zoneinfo import ZoneInfo


@dataclass(frozen=True)
class ServiceProfile:
    service_id: str
    specialty: str
    duration_minutes: int
    required_resources: frozenset[str] = frozenset()
    buffer_before_minutes: int = 0
    buffer_after_minutes: int = 0
    minimum_notice_minutes: int = 0
    first_visit_allowed: bool = True
    requires_human_approval: bool = False

    def __post_init__(self) -> None:
        if not self.service_id or not self.specialty:
            raise ValueError("Serviço e especialidade são obrigatórios")
        if self.duration_minutes <= 0:
            raise ValueError("A duração precisa ser positiva")
        if any(v < 0 for v in (
            self.buffer_before_minutes, self.buffer_after_minutes,
            self.minimum_notice_minutes,
        )):
            raise ValueError("Intervalos e antecedência não podem ser negativos")


@dataclass(frozen=True)
class Practitioner:
    professional_id: str
    specialties: frozenset[str]
    permitted_service_ids: frozenset[str] = frozenset()
    active: bool = True


@dataclass(frozen=True)
class Slot:
    slot_id: str
    service_id: str
    professional_id: str
    unit_id: str
    start: datetime
    end: datetime
    resource_ids: frozenset[str] = frozenset()
    status: str = "available"
    source_version: str = ""  # Identificador de versão/ETag: confirmar no motor antes de gravar

    def __post_init__(self) -> None:
        _ensure_aware(self.start)
        _ensure_aware(self.end)
        if self.end <= self.start:
            raise ValueError("Vaga com período inválido")


@dataclass(frozen=True)
class Appointment:
    appointment_id: str
    patient_token: str
    professional_id: str
    unit_id: str
    start: datetime
    end: datetime
    resource_ids: frozenset[str] = frozenset()
    buffer_before_minutes: int = 0
    buffer_after_minutes: int = 0
    status: str = "confirmed"

    def __post_init__(self) -> None:
        _ensure_aware(self.start)
        _ensure_aware(self.end)
        if self.end <= self.start:
            raise ValueError("Atendimento com período inválido")
        if self.buffer_before_minutes < 0 or self.buffer_after_minutes < 0:
            raise ValueError("Intervalo de atendimento inválido")


@dataclass(frozen=True)
class OfferRequest:
    service_id: str
    patient_token: str
    contact_authorized: bool
    first_visit: bool = False
    allowed_professional_ids: frozenset[str] = frozenset()
    allowed_unit_ids: frozenset[str] = frozenset()
    not_before: datetime | None = None
    not_after: datetime | None = None

    def __post_init__(self) -> None:
        if self.not_before is not None:
            _ensure_aware(self.not_before)
        if self.not_after is not None:
            _ensure_aware(self.not_after)
        if self.not_before and self.not_after and self.not_before > self.not_after:
            raise ValueError("Período de interesse inválido")


@dataclass(frozen=True)
class Eligibility:
    permitted: bool
    reason: str
    requires_human_approval: bool = False


def _ensure_aware(moment: datetime) -> None:
    if not isinstance(moment, datetime) or moment.tzinfo is None or moment.utcoffset() is None:
        raise ValueError("Datas precisam de fuso horário explícito")


def _overlap(a_start: datetime, a_end: datetime, b_start: datetime, b_end: datetime) -> bool:
    return a_start < b_end and b_start < a_end


def evaluate_slot(
    request: OfferRequest,
    service: ServiceProfile,
    professional: Practitioner,
    slot: Slot,
    existing_appointments: Iterable[Appointment],
    *,
    now: datetime,
) -> Eligibility:
    """Valida uma vaga EXISTENTE, não inventa disponibilidade nem grava alterações.

    'requires_human_approval' significa que a vaga NÃO pode ser oferecida
    automaticamente antes de liberação da equipe responsável.
    """
    _ensure_aware(now)
    if not request.contact_authorized:
        return Eligibility(False, "contato_nao_autorizado")
    if request.service_id != service.service_id or slot.service_id != service.service_id:
        return Eligibility(False, "servico_incompativel")
    if not professional.active or slot.professional_id != professional.professional_id:
        return Eligibility(False, "profissional_indisponivel")
    if service.specialty not in professional.specialties:
        return Eligibility(False, "especialidade_incompativel")
    if professional.permitted_service_ids and service.service_id not in professional.permitted_service_ids:
        return Eligibility(False, "profissional_nao_habilitado_para_servico")
    if request.allowed_professional_ids and slot.professional_id not in request.allowed_professional_ids:
        return Eligibility(False, "profissional_nao_aceito")
    if request.allowed_unit_ids and slot.unit_id not in request.allowed_unit_ids:
        return Eligibility(False, "unidade_nao_aceita")
    if slot.status != "available":
        return Eligibility(False, "vaga_nao_livre")
    if slot.start < now + timedelta(minutes=service.minimum_notice_minutes):
        return Eligibility(False, "antecedencia_insuficiente")
    if request.first_visit and not service.first_visit_allowed:
        return Eligibility(False, "primeira_consulta_nao_permitida")
    if not service.required_resources.issubset(slot.resource_ids):
        return Eligibility(False, "recurso_necessario_ausente")
    required_end = slot.start + timedelta(minutes=service.duration_minutes)
    if required_end + timedelta(minutes=service.buffer_after_minutes) > slot.end:
        return Eligibility(False, "duracao_ou_intervalo_insuficiente")
    if request.not_before and slot.start < request.not_before:
        return Eligibility(False, "fora_do_periodo_solicitado")
    if request.not_after and required_end > request.not_after:
        return Eligibility(False, "fora_do_periodo_solicitado")

    protected_start = slot.start - timedelta(minutes=service.buffer_before_minutes)
    protected_end = required_end + timedelta(minutes=service.buffer_after_minutes)
    for appt in existing_appointments:
        # Cancelamentos comprovadamente concluídos são ignorados. 'pending_cancel'
        # e outros estados não conclusivos continuam ocupando o horário.
        if appt.status == "cancelled":
            continue
        occupied_start = appt.start - timedelta(minutes=appt.buffer_before_minutes)
        occupied_end = appt.end + timedelta(minutes=appt.buffer_after_minutes)
        if not _overlap(protected_start, protected_end, occupied_start, occupied_end):
            continue
        if appt.patient_token == request.patient_token:
            return Eligibility(False, "paciente_tem_outro_atendimento")
        if appt.professional_id == slot.professional_id:
            return Eligibility(False, "conflito_profissional")
        if appt.unit_id == slot.unit_id and appt.resource_ids.intersection(
            service.required_resources
        ):
            return Eligibility(False, "conflito_recurso")

    if service.requires_human_approval:
        return Eligibility(False, "aprovacao_humana_necessaria", True)
    return Eligibility(True, "apto_para_oferta")


def available_options(
    request: OfferRequest,
    service: ServiceProfile,
    practitioners: dict[str, Practitioner],
    slots: Iterable[Slot],
    existing_appointments: Iterable[Appointment],
    *,
    now: datetime,
) -> list[Slot]:
    """Lista TODAS as opções válidas, ordenadas, sem limite artificial de oferta.

    A lista é provisória: o sistema que efetiva a remarcação deve reler
    disponibilidade, ETag/versão e autorização após a escolha explícita.
    """
    appointments = tuple(existing_appointments)
    accepted: list[Slot] = []
    seen: set[tuple[str, str, str, datetime]] = set()
    for slot in slots:
        professional = practitioners.get(slot.professional_id)
        if professional is None:
            continue
        result = evaluate_slot(request, service, professional, slot, appointments, now=now)
        key = (slot.professional_id, slot.unit_id, slot.service_id, slot.start)
        if result.permitted and key not in seen:
            accepted.append(slot)
            seen.add(key)
    return sorted(accepted, key=lambda slot: (slot.start, slot.professional_id, slot.unit_id))


def format_options_message(slots: Iterable[Slot], *, timezone: str = "America/Sao_Paulo") -> str:
    """Mensagem breve com todas as alternativas; sem prometer vaga definitiva.

    Não envia mensagens: a comunicação real depende de integração e consentimento.
    """
    local_tz = ZoneInfo(timezone)
    all_slots = list(slots)
    if not all_slots:
        return "No momento, não encontramos horários compatíveis."
    # Se duas opções caem no mesmo horário, distinguir profissional e unidade.
    # Ao integrar com a v0.9, trocar IDs técnicos por nomes públicos amigáveis.
    counts: dict[str, int] = {}
    for slot in all_slots:
        stamp = slot.start.astimezone(local_tz).strftime("%d/%m às %H:%M")
        counts[stamp] = counts.get(stamp, 0) + 1
    labels = []
    for i, slot in enumerate(all_slots, start=1):
        stamp = slot.start.astimezone(local_tz).strftime("%d/%m às %H:%M")
        suffix = (
            f" — profissional {slot.professional_id}, unidade {slot.unit_id}"
            if counts[stamp] > 1 else ""
        )
        labels.append(f"{i}. {stamp}{suffix}")
    return (
        "Surgiram opções de antecipação:\n" + "\n".join(labels)
        + "\nQual você prefere? Sujeito à confirmação da agenda."
    )
