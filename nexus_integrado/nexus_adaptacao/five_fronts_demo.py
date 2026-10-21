"""Five-front, offline-only coordination for a fictional NEXUS clinic demonstration.

Combines the existing security/calendar, agenda, financial and B2B contracts.
This is NOT a server endpoint, a provider integration, or a production approval.
No patient identity, appointment write, invoice or outbound message is accepted.
"""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal, InvalidOperation

from .aggregate_metrics import PeriodTotals
from .availability_contract import CalendarView, preference_prompt
from .calendar_source_gate import CalendarSource, prepare_readonly_offer
from .lead_qualification import ClinicProfile
from .lead_pipeline import B2BLead
from .pilot_decision import decide_fictional_pilot


def _verify_budget(budget: dict) -> None:
    """Reject incomplete or production-looking budgets; all amounts are assumptions."""
    if not isinstance(budget, dict):
        raise ValueError("Orçamento inexistente")
    required = ("simulation_only", "does_not_invoice",
                "human_approval_required", "doctors_not_priced_separately")
    if any(budget.get(key) is not True for key in required):
        raise ValueError("Orçamento não é uma simulação aprovada para demonstração")
    if type(budget.get("review_required")) is not bool:
        raise ValueError("Revisão financeira ausente")
    revenue = budget.get("monthly_revenue_brl")
    if not isinstance(revenue, str):
        raise ValueError("Receita estimada não informada")
    try:
        amount = Decimal(revenue)
    except (InvalidOperation, ValueError) as exc:
        raise ValueError("Receita estimada inválida") from exc
    if not amount.is_finite() or amount < 0:
        raise ValueError("Receita estimada inválida")
    warnings = budget.get("warning_codes")
    if not isinstance(warnings, list) or any(not isinstance(code, str) or
                                             not code or len(code) > 80 for code in warnings):
        raise ValueError("Códigos de risco inválidos")
    if bool(warnings) != budget["review_required"]:
        raise ValueError("Avisos e revisão financeira inconsistentes")


def coordinate_fictional_demo(*, clinic_id: str, view: CalendarView,
                              source: CalendarSource,
                              allowed_calendar_ids: tuple[str, ...],
                              profile: ClinicProfile, lead: B2BLead,
                              agenda_totals: PeriodTotals, budget: dict,
                              now: datetime) -> dict:
    """Prepare a safe *plan* across five fronts, never a real clinic operation.

    Caller-supplied mock evidence remains unverified externally. The demo refuses
    a purported Google source to prevent provider attestations from being
    represented as genuine OAuth. Any future real integration needs its own
    authenticated provider boundary and an explicit separate patient confirmation.
    """
    _verify_budget(budget)
    if not isinstance(source, CalendarSource) or source.provider != "offline_mock":
        raise PermissionError("Demonstração só aceita origem fictícia")
    calendar = prepare_readonly_offer(view, source, clinic_id=clinic_id,
                                       allowed_calendar_ids=allowed_calendar_ids,
                                       now=now)
    preference = preference_prompt(view, now=now)
    commercial = decide_fictional_pilot(profile=profile, lead=lead,
                                         agenda=agenda_totals, budget=budget)
    action = commercial["suggested_next_action"]
    # Never propose a hands-on calendar demonstration with no mock slots.
    if action == "oferecer_demo_ficticia_sem_dados_reais" and not calendar["available_count"]:
        action = "preparar_horarios_ficticios_para_demo"
    return {
        "clinic_id": clinic_id,
        "mode": "offline_fictional_read_only",
        "security": {
            "tenant_calendar_checked": True,
            "actual_operator_auth_verified": False,
            "production_authorized": False,
            "patient_data_used": False,
        },
        "agenda": {
            "mock_slots_available": calendar["available_count"],
            "preference_menu": preference,
            "appointments_written": 0,
            "requires_real_calendar_refresh_and_second_confirmation": True,
        },
        "integrations": {
            "mock_calendar_only": True,
            "google_oauth_verified": False,
            "whatsapp_provider_verified": False,
            "external_calls_made": 0,
        },
        "billing": {
            "estimated_monthly_revenue_brl": budget["monthly_revenue_brl"],
            "financial_review_required": budget["review_required"],
            "warning_codes": list(budget["warning_codes"]),
            "patients_billed": 0,
            "invoice_issued": False,
            "operator_approval_required": True,
        },
        "acquisition": {
            "priority": commercial["priority"],
            "suggested_next_action": action,
            "contact_sent": False,
            "pilot_activated": False,
        },
        "real_world_actions_performed": False,
        "production_approved": False,
    }
