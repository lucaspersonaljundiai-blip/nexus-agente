"""Commercial qualification + offline pilot gate; never contacts clinics or patients."""
from __future__ import annotations
from .lead_qualification import ClinicProfile, qualify
from .lead_pipeline import B2BLead
from .aggregate_metrics import PeriodTotals, build_clinic_summary


def decide_fictional_pilot(*, profile: ClinicProfile, lead: B2BLead,
                            agenda: PeriodTotals, budget: dict) -> dict:
    if not isinstance(profile, ClinicProfile) or not isinstance(lead, B2BLead) or not isinstance(agenda, PeriodTotals):
        raise ValueError('Dados comerciais inválidos')
    if not isinstance(budget, dict) or budget.get('simulation_only') is not True or type(budget.get('review_required')) is not bool:
        raise ValueError('Orçamento simulado verificável obrigatório')
    score = qualify(profile)
    # Terminal CRM states override any previous opt-in or readiness flags.
    # A disqualified organization must never receive another proposed approach.
    if lead.stage == 'disqualified':
        action = 'nao_contatar_lead_desqualificado'
    elif lead.stage == 'contracted':
        action = 'cliente_ja_contratado_sem_prospeccao'
    elif not lead.business_contact_permission or not profile.decision_maker_opted_in:
        action = 'aguardar_consentimento_empresarial'
    elif budget['review_required']:
        action = 'revisar_custos_antes_da_proposta'
    elif not lead.diagnosed_problem:
        action = 'realizar_diagnostico_comercial'
    elif not lead.readiness_for_pilot:
        action = 'preparar_demo_com_dados_ficticios'
    elif score['priority'] == 'baixa':
        action = 'validar_adequacao_do_produto'
    else:
        action = 'oferecer_demo_ficticia_sem_dados_reais'
    return {'priority': score['priority'], 'score': score['score'],
            'suggested_next_action': action,
            'agenda_utilization_pct': build_clinic_summary(agenda)['utilization_pct'],
            'contact_sent': False, 'pilot_activated': False, 'production_approved': False,
            'does_not_use_patient_identifiers': True}
