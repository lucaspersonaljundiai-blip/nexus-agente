"""Conservative offline cost simulator for the per-clinic pricing model.

NOT a price approval, Meta tariff lookup, invoicing system or accounting ledger.
Costs must be supplied from trustworthy provider invoices and observed pilot use.
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from .billing import ClinicPlan, quote

CENT = Decimal('0.01')


def _nonnegative(value: object, label: str) -> Decimal:
    if isinstance(value, bool):
        raise ValueError(f'{label}: número inválido')
    try:
        number = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValueError(f'{label}: número inválido') from exc
    if not number.is_finite() or number < 0:
        raise ValueError(f'{label}: número inválido')
    return number


def _currency(value: Decimal) -> str:
    return str(value.quantize(CENT, rounding=ROUND_HALF_UP))


def simulate_unit_economics(*, plan: ClinicPlan, patients: int,
                            average_messages_per_patient: object,
                            provider_cost_per_message_brl: object,
                            ai_cost_per_patient_brl: object,
                            infrastructure_brl: object,
                            support_brl: object,
                            taxes_fraction: object = '0',
                            base_discount: object = '0',
                            observation: bool = False) -> dict:
    """Forecast one clinic for a calendar month. No real usage is inferred.

    Taxes are a planning assumption on gross revenue, not tax advice.
    Provider costs are modeled even for free observation months; if no live
    conversations occur during observation, patients and messages should be 0.
    """
    if type(patients) is not int or patients < 0:
        raise ValueError('Quantidade inválida')
    if not isinstance(plan, ClinicPlan):
        raise TypeError('Plano inválido')
    volume = _nonnegative(average_messages_per_patient, 'Mensagens por paciente')
    per_message = _nonnegative(provider_cost_per_message_brl, 'Custo do provedor')
    per_patient = _nonnegative(ai_cost_per_patient_brl, 'Custo da IA')
    infra = _nonnegative(infrastructure_brl, 'Infraestrutura')
    support = _nonnegative(support_brl, 'Suporte')
    taxes = _nonnegative(taxes_fraction, 'Alíquota estimada')
    discount = _nonnegative(base_discount, 'Desconto')
    if taxes > 1 or discount > 1:
        raise ValueError('Fração maior que 100%')
    q = quote(plan, patients, base_discount=discount, observation=observation)
    revenue = Decimal(q['total_brl'])
    provider = Decimal(patients) * volume * per_message
    ai = Decimal(patients) * per_patient
    variable = provider + ai
    fixed = infra + support
    tax_cost = revenue * taxes
    total_cost = variable + fixed + tax_cost
    result = revenue - total_cost
    return {
        'plan': plan.name,
        'patients': patients,
        'revenue_brl': _currency(revenue),
        'provider_brl': _currency(provider),
        'ai_brl': _currency(ai),
        'variable_cost_brl': _currency(variable),
        'fixed_cost_brl': _currency(fixed),
        'tax_estimate_brl': _currency(tax_cost),
        'total_cost_brl': _currency(total_cost),
        'operating_contribution_brl': _currency(result),
        'operating_margin_pct': str((result / revenue * 100).quantize(CENT, rounding=ROUND_HALF_UP)) if revenue else None,
        'negative_contribution': result < 0,
        'simulation_only': True,
        'prices_not_approved': True,
        'does_not_invoice': True,
    }


def simulate_volume_scenarios(*, plans: dict[str, ClinicPlan], volumes: tuple[int, ...],
                              cost_assumptions: dict) -> list[dict]:
    """Compare demand and cost without introducing doctor-based charges."""
    if not isinstance(plans, dict) or not plans or not isinstance(volumes, tuple) or not volumes:
        raise ValueError('Cenários ausentes')
    if len(plans) > 20 or len(volumes) > 100:
        raise ValueError('Cenários excessivos')
    rows = []
    for name, plan in plans.items():
        if name != plan.name:
            raise ValueError('Catálogo inconsistente')
        for patients in volumes:
            rows.append(simulate_unit_economics(plan=plan, patients=patients, **cost_assumptions))
    return rows
