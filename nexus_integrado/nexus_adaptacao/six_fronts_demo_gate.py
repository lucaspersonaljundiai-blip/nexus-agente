"""Six-front OFFLINE readiness: five-front mock preflight + clinician UX.

This is a privacy-conservative CHECK over caller-supplied synthetic reports.
It does not read patients, validate operator sessions, send proposals, approve
pilots, or certify real clinical or provider integrations.

The three-field brief is not a patient-history excerpt: historical metrics,
notes, contact details and insurance must remain in dedicated panel areas.
"""
from __future__ import annotations

from .briefing_view import BARE_YES, EXAMS_UNCERTAIN, _fold


_SUMMARY_KEYS = frozenset({"motivo", "retorno", "exames"})
_ALLOWED_VIEWS = frozenset({"pronto", "aguardando_informacoes"})
_FIVE_CODES = frozenset({
    "financial_assumptions_mismatch", "crm_stage_not_ready",
    "business_contact_not_permitted", "commercial_diagnosis_not_ready",
    "financial_review_required", "no_mock_slots", "demo_offer_not_eligible",
})


def assess_six_fronts_fictional_demo(*, five_front_preflight: dict,
                                    clinician_briefing_view: dict) -> dict:
    """Only report whether a synthetic six-front demo is ready for HUMAN review.

    No contents of the clinical briefing, its prompts or patient names are
    copied to the output. This method is NOT allowed to turn a mock data gate
    into permission to contact a patient or launch a live workflow.
    """
    p = five_front_preflight
    v = clinician_briefing_view
    if (type(p) is not dict or
            p.get("mode") != "offline_fictional_preflight" or
            p.get("real_pilot_authorized") is not False or
            p.get("requires_human_approval") is not True or
            type(p.get("provider_actions")) is not int or p.get("provider_actions") != 0 or
            type(p.get("appointments_created")) is not int or p.get("appointments_created") != 0 or
            type(p.get("patients_invoiced")) is not int or p.get("patients_invoiced") != 0 or
            type(p.get("mock_demo_blockers")) is not list or
            any(type(b) is not str or b not in _FIVE_CODES
                for b in p["mock_demo_blockers"]) or
            type(p.get("fictional_demo_may_be_presented_for_human_review"))
            is not bool):
        raise ValueError("Pré-verificação fictícia de cinco frentes inválida")
    if (type(v) is not dict or v.get("demo_only") is not True or
            v.get("status") not in _ALLOWED_VIEWS or
            type(v.get("coleta_pendente")) is not list or
            any(type(q) is not str for q in v["coleta_pendente"])):
        raise ValueError("Prévia clínica fictícia inválida")
    panel = v.get("painel")
    if type(panel) is not dict or type(panel.get("resumo")) is not dict:
        raise ValueError("Resumo do profissional ausente")
    summary = panel["resumo"]
    short = v.get("resumo_whatsapp")
    reasons = list(p["mock_demo_blockers"])

    separated = ("historico" in panel and
                 type(panel["historico"]) is dict and
                 "historico" not in summary and
                 "observacoes" in panel and
                 "convenio" in panel and "consultas" in panel)
    summary_exact = set(summary) == _SUMMARY_KEYS
    short_exact = type(short) is dict and set(short) == _SUMMARY_KEYS
    if not separated or not summary_exact or (
            short is not None and not short_exact):
        reasons.append("briefing_privacy_separation_invalid")

    # Strictly reject premature "pronto" from mixed/partial data; suppress
    # values from the returned audit report even when caller asserts readiness.
    complete = (
        not v["coleta_pendente"] and v["status"] == "pronto" and
        short_exact and summary_exact and separated and
        summary == short and
        isinstance(summary["motivo"], str) and bool(summary["motivo"].strip()) and
        summary["retorno"] in ("Sim", "Não") and
        isinstance(summary["exames"], str) and bool(summary["exames"].strip()) and
        _fold(summary["exames"]) not in BARE_YES and
        _fold(summary["exames"]) not in EXAMS_UNCERTAIN
    )
    if not complete:
        reasons.append("briefing_requires_essential_patient_answers")

    if p["fictional_demo_may_be_presented_for_human_review"] is False:
        reasons.append("five_front_preflight_not_ready")
    if p["mock_demo_blockers"] and p["fictional_demo_may_be_presented_for_human_review"] is True:
        reasons.append("inconsistent_preflight_claim")
    # Dedup preserve explicit issue order; no clinical texts or contact IDs.
    blockers = list(dict.fromkeys(reasons))
    return {
        "six_fronts": (
            "security", "appointments", "integrations", "internal_costs",
            "b2b_acquisition", "patient_professional_experience",
        ),
        "fictional_six_front_demo_ready_for_human_review": not blockers,
        "briefing_exactly_three_fields": summary_exact and short_exact,
        "clinical_history_is_in_separate_panel_area": separated,
        "essential_clinician_briefing_complete": bool(complete),
        "blockers": blockers,
        "patient_name_included": False,
        "patient_contact_included": False,
        "clinical_reason_or_exam_text_included": False,
        "business_outreach_sent": 0,
        "messages_sent": 0,
        "google_calendar_writes": 0,
        "invoices_issued": 0,
        "real_pilot_authorized": False,
        "human_approval_required": True,
        "real_provider_evidence_verified": False,
        "simulation_only": True,
    }
