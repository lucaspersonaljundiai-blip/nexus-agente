"""Transparent unit economics for hypothetical per-clinic patient billing.

No actual Meta rates embedded: costs vary by category, origin, geography,
volumes and provider agreements. Every assumption must be supplied explicitly.
"""
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from .billing import ClinicPlan, quote, SIMULATION_PLANS

_CENT=Decimal('0.01')


def _nonnegative(value):
    try: d=Decimal(str(value))
    except (InvalidOperation,TypeError,ValueError) as exc: raise ValueError('Hipótese financeira inválida') from exc
    if not d.is_finite() or d<0: raise ValueError('Hipótese financeira inválida')
    return d


@dataclass(frozen=True)
class CostAssumptions:
    messages_per_patient: Decimal
    average_provider_message_brl: Decimal
    average_ai_cost_per_patient_brl: Decimal
    monthly_fixed_cost_brl: Decimal
    payment_fee_percent: Decimal

    def __post_init__(self):
        for name in ('messages_per_patient','average_provider_message_brl',
                     'average_ai_cost_per_patient_brl','monthly_fixed_cost_brl','payment_fee_percent'):
            value=_nonnegative(getattr(self,name))
            object.__setattr__(self,name,value)
        if self.payment_fee_percent>100:
            raise ValueError('Taxa de pagamento acima de 100%')


def forecast(plan: ClinicPlan, patients: int, assumptions: CostAssumptions, *,
             founder_discount=Decimal('0'), observation=False) -> dict:
    if not isinstance(assumptions,CostAssumptions):
        raise TypeError('Custos esperados explícitos obrigatórios')
    sale=quote(plan,patients,base_discount=founder_discount,observation=observation)
    revenue=Decimal(sale['total_brl'])
    provider=patients*assumptions.messages_per_patient*assumptions.average_provider_message_brl
    ai=patients*assumptions.average_ai_cost_per_patient_brl
    fixed=assumptions.monthly_fixed_cost_brl
    payments=revenue*assumptions.payment_fee_percent/100
    total=provider+ai+fixed+payments
    margin=revenue-total
    return {
        'plan':plan.name,'patients':patients,'revenue_hypothesis_brl':str(revenue.quantize(_CENT)),
        'provider_cost_brl':str(provider.quantize(_CENT,rounding=ROUND_HALF_UP)),
        'ai_cost_brl':str(ai.quantize(_CENT,rounding=ROUND_HALF_UP)),
        'fixed_cost_brl':str(fixed.quantize(_CENT,rounding=ROUND_HALF_UP)),
        'payment_fees_brl':str(payments.quantize(_CENT,rounding=ROUND_HALF_UP)),
        'total_cost_brl':str(total.quantize(_CENT,rounding=ROUND_HALF_UP)),
        'contribution_brl':str(margin.quantize(_CENT,rounding=ROUND_HALF_UP)),
        'contribution_margin_percent':str((margin/revenue*100).quantize(_CENT) if revenue else Decimal('0.00')),
        'negative_contribution':margin<0,
        'observation_free':observation,'simulation_only':True,
        'notes':['Dados de custos são hipóteses, não cotações oficiais.',
                 'Custos de infraestrutura e impostos só estão incluídos se inseridos nas premissas.',
                 'Não representa cobrança ou receita real.']
    }


def compare_plans(patients:int, assumptions:CostAssumptions, *,founder_discount=Decimal('0'),
                  plans:dict[str,ClinicPlan]|None=None)->dict:
    catalog=SIMULATION_PLANS if plans is None else plans
    if not isinstance(catalog,dict) or not catalog:
        raise ValueError('Catálogo inválido')
    rows=[]
    for name,plan in catalog.items():
        if not isinstance(plan,ClinicPlan) or name!=plan.name: raise ValueError('Plano inválido')
        row=forecast(plan,patients,assumptions,founder_discount=founder_discount)
        rows.append(row)
    best=min(rows,key=lambda r:(Decimal(r['revenue_hypothesis_brl']),r['plan']))
    return {'count':patients,'cheapest_for_clinic':best['plan'],
            'scenarios':rows,'auto_changes_contract':False,'simulation_only':True}