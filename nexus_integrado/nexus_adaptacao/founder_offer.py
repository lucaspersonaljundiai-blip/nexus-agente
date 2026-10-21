"""Fictional commercial scenarios for up to three consenting founder clinics.

Not a signed offer, contact automation, published tariff or billing activation.
"""
from __future__ import annotations
from decimal import Decimal
from .billing import ClinicPlan, quote
from .lead_pipeline import B2BLead


def founder_simulation(*, lead: B2BLead, founder_position: int, plan: ClinicPlan,
                       projected_unique_patients: int, paid_month_number: int) -> dict:
    if not isinstance(lead, B2BLead) or not lead.business_contact_permission:
        raise PermissionError('Contato comercial sem permissão')
    if lead.stage in ('disqualified', 'contracted'):
        raise PermissionError('Clínica encerrada no funil não pode receber proposta fundadora')
    if type(founder_position) is not int or not 1 <= founder_position <= 3:
        raise ValueError('Apenas três clínicas fundadoras na hipótese')
    if type(paid_month_number) is not int or paid_month_number < 0:
        raise ValueError('Ciclo inválido')
    if not isinstance(plan, ClinicPlan):
        raise TypeError('Plano inválido')
    observation = paid_month_number == 0
    discount = Decimal('0.50') if 1 <= paid_month_number <= 3 else Decimal('0')
    calculation = quote(plan, projected_unique_patients,
                        base_discount=discount, observation=observation)
    return {'founder_position': founder_position, 'business_lead_id': lead.lead_id,
            'observation_days_scenario': 30, 'paid_month_number': paid_month_number,
            'discount_on_base_only': str(discount), 'estimated_total_brl': calculation['total_brl'],
            'discount_not_permanent': True, 'simulated_prices_not_approved': True,
            'outreach_sent': False, 'contract_signed': False, 'billing_activated': False}
