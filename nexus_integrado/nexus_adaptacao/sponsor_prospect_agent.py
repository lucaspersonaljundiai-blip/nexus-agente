"""NEXUS Patrocinios — prospeccao comercial com pesquisa publica verificavel.

Roda sem API paga; pesquisa nova via web/search deve ser realizada pelo agente
agendado e seus resultados inseridos apenas apos checar fontes oficiais.
Nenhum e-mail, WhatsApp ou contrato enviado; sem acessar prontuarios,
contatos de pacientes, motivo da consulta ou historico medico.

Publicidade (se aprovada) APENAS em area administrativa/profissional
explicitamente rotulada. Nunca em atendimento, escolha de procedimento,
orientacoes clinicas ou mensagens de pacientes.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from urllib.parse import urlparse

_ALLOWED_CATEGORIES = frozenset((
    "materiais_odontologicos", "equipamentos_clinicos",
    "biosseguranca", "educacao_profissional", "laboratorios",
))
_CANDIDATES = (
    ("Dental Cremer / Henry Schein", "materiais_odontologicos",
     "https://www.dentalcremer.com.br/empresa",
     "Distribuicao de materiais e equipamentos para dentistas e clinicas", 5, 5),
    ("Angelus", "materiais_odontologicos",
     "https://angelus.ind.br/pt-br/sobre-nos/",
     "Industria de produtos odontologicos para profissionais", 5, 4),
    ("Gnatus", "equipamentos_clinicos",
     "https://www.gnatus.com.br/empresa/",
     "Fabricante de equipamentos odontologicos", 5, 4),
    ("Dabi Atlante", "equipamentos_clinicos",
     "https://www.dabi.com.br",
     "Industria de equipamentos odontologicos listada pela Brazilian Health Devices", 5, 4),
    ("FGM Produtos Odontologicos", "materiais_odontologicos",
     "https://www.fgm.ind.br",
     "Produtos e materiais odontologicos listados pela Brazilian Health Devices", 5, 4),
    ("Cristofoli", "biosseguranca",
     "https://www.cristofoli.com",
     "Equipamentos de biosseguranca listados pela Brazilian Health Devices", 5, 4),
)


@dataclass(frozen=True)
class Prospect:
    name: str
    category: str
    official_url: str
    business_rationale: str
    audience_fit: int
    clinic_relevance: int
    evidence_checked_on: str
    contact_status: str = "not_contacted"

    def __post_init__(self):
        if not isinstance(self.name,str) or not 2 <= len(self.name) <= 120:
            raise ValueError("Invalid prospect name")
        if self.category not in _ALLOWED_CATEGORIES:
            raise ValueError("Unapproved sponsor sector")
        parsed=urlparse(self.official_url)
        if (parsed.scheme!="https" or not parsed.hostname
                or parsed.username or parsed.password):
            raise ValueError("Official HTTPS source required")
        if not all(type(x) is int and 1 <= x <= 5 for x in
                   (self.audience_fit,self.clinic_relevance)):
            raise ValueError("Invalid evidence-bound score")
        if self.contact_status != "not_contacted":
            raise PermissionError("No outreach without operator approval")
        date.fromisoformat(self.evidence_checked_on)

    @property
    def priority_score(self) -> int:
        """Only market fit, never assumed sponsor willingness or financial return."""
        return self.audience_fit*10+self.clinic_relevance*8


def initial_shortlist(*, evidence_checked_on: str = "2026-10-22") -> list[dict]:
    records=[
        Prospect(name, category, url, reason, audience, fit, evidence_checked_on)
        for name,category,url,reason,audience,fit in _CANDIDATES
    ]
    return [{
        "company":p.name,
        "category":p.category,
        "official_source":p.official_url,
        "audience_rationale":p.business_rationale,
        "priority_score":p.priority_score,
        "prospect_status":"fit_only_not_contacted",
        "sponsorship_interest_confirmed":False,
        "sponsorship_budget_known":False,
        "requires_human_approval_for_contact":True,
    } for p in sorted(records,key=lambda a:-a.priority_score)]


def ad_policy_snapshot() -> dict:
    return {
        "agent":"NEXUS Patrocinios",
        "mission":"find public B2B advertisers for possible free clinic tier",
        "search_sources":["official company websites","trade associations"],
        "allowed_surfaces":["administrative_dashboard","professional_supplies_section"],
        "excluded_surfaces":[
            "patient_whatsapp","appointment_confirmation","clinical_briefing",
            "professional_medical_advice","patient_health_history",
        ],
        "ads_require_visible_sponsored_label":True,
        "patient_health_data_for_ad_targeting":False,
        "patient_contact_info_shared":False,
        "outreach_requires_owner_approval":True,
        "pricing_dependent_on_real_aggregate_impressions":True,
        "paid_research_credits_allowed":False,
        "auto_send_messages":False,
        "auto_sign_contracts":False,
        "connected_to_real_ad_platform":False,
    }
