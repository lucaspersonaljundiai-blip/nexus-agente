"""Pre-sale per-clinic margin / patient volume budget, no automated charges."""
from __future__ import annotations
from decimal import Decimal, ROUND_UP
from .billing import ClinicPlan
from .financial_scenarios import simulate_unit_economics
from .cost_guardrails import cost_guardrail


def plan_operating_budget(*, plan: ClinicPlan, expected_patients: int,
                          expected_messages_per_patient: object, provider_per_message_brl: object,
                          ai_per_patient_brl: object, infra_brl: object, support_brl: object,
                          tax_rate: object, monthly_variable_cost_cap_brl: object,
                          minimum_margin_pct: object = '15') -> dict:
    """One contract per clinic. Verify provider costs externally before quoting."""
    projection = simulate_unit_economics(
        plan=plan, patients=expected_patients,
        average_messages_per_patient=expected_messages_per_patient,
        provider_cost_per_message_brl=provider_per_message_brl,
        ai_cost_per_patient_brl=ai_per_patient_brl,
        infrastructure_brl=infra_brl, support_brl=support_brl, taxes_fraction=tax_rate)
    guard = cost_guardrail(projected_patients=expected_patients,
                          messages_per_patient=expected_messages_per_patient,
                          message_unit_brl=provider_per_message_brl,
                          ai_unit_brl=ai_per_patient_brl,
                          monthly_cost_ceiling_brl=monthly_variable_cost_cap_brl)
    try:
        minimum = Decimal(str(minimum_margin_pct))
    except Exception as exc:
        raise ValueError('Margem mínima inválida') from exc
    if not minimum.is_finite() or not 0 <= minimum <= 100:
        raise ValueError('Margem mínima inválida')
    margin = projection['operating_margin_pct']
    margin_below = margin is None or Decimal(margin) < minimum
    risks = []
    if guard['manual_review_required']:
        risks.append('above_variable_cost_cap')
    if projection['negative_contribution']:
        risks.append('negative_contribution')
    if margin_below:
        risks.append('below_minimum_margin')
    return {'clinic_plan': plan.name, 'expected_patients': expected_patients,
            'monthly_revenue_brl': projection['revenue_brl'],
            'estimated_contribution_brl': projection['operating_contribution_brl'],
            'variable_cost_brl': guard['projected_variable_cost_brl'],
            'margin_pct': margin, 'warning_codes': risks,
            'review_required': bool(risks), 'human_approval_required': True,
            'simulation_only': True, 'does_not_invoice': True,
            'doctors_not_priced_separately': True}
