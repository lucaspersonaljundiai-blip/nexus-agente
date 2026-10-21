"""Offline B2B opportunity lifecycle; no outbound messaging, no contact PII."""
from __future__ import annotations
from dataclasses import dataclass, replace
import re

_STEPS = {
    "identified": frozenset({"permitted", "disqualified"}),
    "permitted": frozenset({"diagnosis_offered", "disqualified"}),
    "diagnosis_offered": frozenset({"diagnosis_completed", "disqualified"}),
    "diagnosis_completed": frozenset({"pilot_proposed", "disqualified"}),
    "pilot_proposed": frozenset({"pilot_agreed", "disqualified"}),
    "pilot_agreed": frozenset({"pilot_completed", "disqualified"}),
    "pilot_completed": frozenset({"contracted", "disqualified"}),
    "contracted": frozenset(), "disqualified": frozenset(),
}


@dataclass(frozen=True)
class B2BLead:
    lead_id: str
    stage: str = "identified"
    business_contact_permission: bool = False
    diagnosed_problem: bool = False
    readiness_for_pilot: bool = False

    def __post_init__(self):
        if not isinstance(self.lead_id, str) or not re.fullmatch(r"[a-zA-Z0-9_.-]{1,64}", self.lead_id):
            raise ValueError("Identificador inválido")
        if self.stage not in _STEPS:
            raise ValueError("Estágio desconhecido")
        if any(type(x) is not bool for x in (self.business_contact_permission, self.diagnosed_problem, self.readiness_for_pilot)):
            raise ValueError("Indicador inválido")


def change_stage(lead: B2BLead, stage: str) -> B2BLead:
    if not isinstance(lead, B2BLead) or stage not in _STEPS:
        raise ValueError("Etapa inválida")
    if stage == lead.stage:
        return lead  # idempotent
    if stage not in _STEPS[lead.stage]:
        raise ValueError("Transição de funil inválida")
    # Consent, diagnosis and readiness are revocable assertions. Never
    # allow a stale stage to advance after permission has been withdrawn.
    # Disqualification is always allowed, including after revoked consent.
    if stage != "disqualified" and not lead.business_contact_permission:
        raise PermissionError("Contato empresarial não autorizado")
    if (stage in ("pilot_proposed", "pilot_agreed", "pilot_completed", "contracted")
            and not lead.diagnosed_problem):
        raise ValueError("Diagnóstico ainda não realizado")
    if (stage in ("pilot_agreed", "pilot_completed", "contracted")
            and not lead.readiness_for_pilot):
        raise ValueError("Piloto sem preparação")
    return replace(lead, stage=stage)


def pipeline_totals(leads: tuple[B2BLead, ...]) -> dict:
    if not isinstance(leads, tuple) or any(not isinstance(x, B2BLead) for x in leads):
        raise ValueError("Leads inválidos")
    if len({x.lead_id for x in leads}) != len(leads):
        raise ValueError("Lead duplicado")
    return {"by_stage": {s: sum(x.stage == s for x in leads) for s in _STEPS},
            "total": len(leads), "outreach_performed": False, "not_sales_evidence": True}
