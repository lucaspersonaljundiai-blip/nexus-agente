"""Conservative message-volume stress check for per-clinic pricing proposals.

Two scenarios with the same number of *unique patients served*; only provider
and AI costs vary. No real Meta prices or invoices are inferred.
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation
from .clinic_economics import plan_operating_budget


_REQUIRED = frozenset({
    "plan", "expected_patients", "provider_per_message_brl",
    "ai_per_patient_brl", "infra_brl", "support_brl", "tax_rate",
    "monthly_variable_cost_cap_brl",
})
_OPTIONAL = frozenset({"minimum_margin_pct"})


def _messages(value: object) -> Decimal:
    if isinstance(value, bool):
        raise ValueError("Mensagens por paciente inválidas")
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValueError("Mensagens por paciente inválidas") from exc
    if not amount.is_finite() or not 0 <= amount <= 100000:
        raise ValueError("Mensagens por paciente inválidas")
    return amount


def assess_message_cost_stress(*, plan_inputs: dict,
                               average_messages_per_patient: object,
                               stressed_messages_per_patient: object) -> dict:
    """Simulate a normal month and a heavier month before quoting a clinic."""
    if (not isinstance(plan_inputs, dict) or
            not _REQUIRED.issubset(plan_inputs) or
            set(plan_inputs) - _REQUIRED - _OPTIONAL):
        raise ValueError("Premissas econômicas incompletas ou inesperadas")
    normal_volume = _messages(average_messages_per_patient)
    stress_volume = _messages(stressed_messages_per_patient)
    if stress_volume < normal_volume:
        raise ValueError("Cenário de estresse não pode ser menor que o cenário normal")
    normal = plan_operating_budget(
        **plan_inputs, expected_messages_per_patient=normal_volume)
    stressed = plan_operating_budget(
        **plan_inputs, expected_messages_per_patient=stress_volume)
    if normal["monthly_revenue_brl"] != stressed["monthly_revenue_brl"]:
        raise AssertionError("Cobrança não pode variar com mensagens")
    return {
        "normal_messages_per_patient": str(normal_volume),
        "stress_messages_per_patient": str(stress_volume),
        "same_patient_count": normal["expected_patients"],
        "same_clinic_revenue_brl": normal["monthly_revenue_brl"],
        "normal_variable_cost_brl": normal["variable_cost_brl"],
        "stress_variable_cost_brl": stressed["variable_cost_brl"],
        "normal_margin_pct": normal["margin_pct"],
        "stress_margin_pct": stressed["margin_pct"],
        "normal_risks": list(normal["warning_codes"]),
        "stress_risks": list(stressed["warning_codes"]),
        "manual_financial_review_required": (
            normal["review_required"] or stressed["review_required"]),
        "needs_human_approval": True,
        "simulation_only": True,
        "no_message_based_customer_billing": True,
        "invoice_issued": False,
    }
