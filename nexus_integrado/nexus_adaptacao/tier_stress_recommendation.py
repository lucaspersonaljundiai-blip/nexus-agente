"""Clinic-tier comparison under normal and stressed messaging loads.

The customer is charged for the clinic and unique patients served, never for
professionals or messages. This is a financial hypothesis, not a price quote.
"""
from __future__ import annotations
from decimal import Decimal

from .billing import ClinicPlan
from .cost_stress import assess_message_cost_stress


_ALLOWED_COST_FIELDS = frozenset({
    "provider_per_message_brl", "ai_per_patient_brl", "infra_brl",
    "support_brl", "tax_rate", "monthly_variable_cost_cap_brl",
    "minimum_margin_pct",
})


def compare_clinic_tiers(*, plans: dict[str, ClinicPlan],
                         projected_unique_patients: int,
                         cost_assumptions: dict,
                         average_messages_per_patient: object,
                         stressed_messages_per_patient: object) -> dict:
    """Compare up to 20 simulated tiers without activating contracts."""
    if type(projected_unique_patients) is not int or not 0 <= projected_unique_patients <= 1000000:
        raise ValueError("Quantidade de pacientes inválida")
    if not isinstance(plans, dict) or not 1 <= len(plans) <= 20:
        raise ValueError("Catálogo de planos inválido")
    if not isinstance(cost_assumptions, dict) or not cost_assumptions:
        raise ValueError("Premissas inválidas")
    if set(cost_assumptions) - _ALLOWED_COST_FIELDS:
        raise ValueError("Premissas não reconhecidas")
    mandatory = _ALLOWED_COST_FIELDS - {"minimum_margin_pct"}
    if not mandatory.issubset(cost_assumptions):
        raise ValueError("Premissas incompletas")
    evaluated = []
    for name, plan in sorted(plans.items()):
        if not isinstance(plan, ClinicPlan) or name != plan.name:
            raise ValueError("Plano ou chave de catálogo inválida")
        stress = assess_message_cost_stress(
            plan_inputs={"plan": plan, "expected_patients": projected_unique_patients,
                         **cost_assumptions},
            average_messages_per_patient=average_messages_per_patient,
            stressed_messages_per_patient=stressed_messages_per_patient,
        )
        eligible = not stress["manual_financial_review_required"]
        evaluated.append({
            "plan": name,
            "monthly_revenue_brl": stress["same_clinic_revenue_brl"],
            "stressed_variable_cost_brl": stress["stress_variable_cost_brl"],
            "stressed_margin_pct": stress["stress_margin_pct"],
            "simulated_risks": stress["stress_risks"],
            "passes_scenario_screen": eligible,
        })
    candidates = sorted((Decimal(row["monthly_revenue_brl"]), row["plan"])
                        for row in evaluated if row["passes_scenario_screen"])
    return {
        "projected_unique_patients": projected_unique_patients,
        "evaluated": evaluated,
        "suggested_plan_for_human_review": candidates[0][1] if candidates else None,
        "all_tiers_need_financial_review": not bool(candidates),
        "does_not_auto_switch_contract": True,
        "charges_per_clinic_and_patient_not_message": True,
        "no_real_provider_tariffs_verified": True,
        "simulation_only": True,
        "human_approval_required": True,
    }
