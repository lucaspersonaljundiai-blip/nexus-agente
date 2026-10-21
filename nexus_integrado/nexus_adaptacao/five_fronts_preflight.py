"""Decision-only readiness check across the five NEXUS workstreams.

Every input is fictional or caller-attested. This function cannot authorize a
real pilot, communicate with a clinic, connect Google/Meta, or generate bills.
It prevents a premature sales recommendation when the CRM funnel, agenda,
financial assumptions or opt-in are inconsistent with a proposed mock demo.
"""
from __future__ import annotations

from datetime import datetime

from .aggregate_metrics import PeriodTotals
from .availability_contract import CalendarView
from .billing import ClinicPlan
from .calendar_source_gate import CalendarSource
from .clinic_economics import plan_operating_budget
from .five_fronts_demo import coordinate_fictional_demo
from .lead_pipeline import B2BLead
from .lead_qualification import ClinicProfile
from .pilot_readiness import assess_production_readiness
from .tier_stress_recommendation import compare_clinic_tiers

_DEMO_STAGES = frozenset({
    "diagnosis_completed", "pilot_proposed", "pilot_agreed",
})


def assess_five_fronts_pilot_preflight(*, clinic_id: str,
                                      view: CalendarView, source: CalendarSource,
                                      allowed_calendar_ids: tuple[str, ...],
                                      profile: ClinicProfile, lead: B2BLead,
                                      agenda_totals: PeriodTotals, budget: dict,
                                      plans: dict[str, ClinicPlan],
                                      cost_assumptions: dict,
                                      average_messages_per_patient: object,
                                      stressed_messages_per_patient: object,
                                      now: datetime) -> dict:
    """Produce an operator-readable, zero-action decision for a fake clinic."""
    result = coordinate_fictional_demo(
        clinic_id=clinic_id, view=view, source=source,
        allowed_calendar_ids=allowed_calendar_ids, profile=profile,
        lead=lead, agenda_totals=agenda_totals, budget=budget, now=now,
    )
    if type(budget.get("expected_patients")) is not int:
        raise ValueError("Volume simulado inválido")
    if budget.get("clinic_plan") not in plans:
        raise ValueError("Plano orçamentário fora do catálogo")
    # Independently recompute the expected *normal* month using exactly the
    # assumptions that feed the stress comparison. A caller-supplied budget
    # from another plan or cost sheet cannot silently approve a demo.
    normal_budget = plan_operating_budget(
        plan=plans[budget["clinic_plan"]],
        expected_patients=budget["expected_patients"],
        expected_messages_per_patient=average_messages_per_patient,
        **cost_assumptions,
    )
    budget_fields = (
        "clinic_plan", "expected_patients", "monthly_revenue_brl",
        "estimated_contribution_brl", "variable_cost_brl", "margin_pct",
        "warning_codes", "review_required",
    )
    assumptions_consistent = all(
        budget.get(field) == normal_budget.get(field) for field in budget_fields)
    economics = compare_clinic_tiers(
        plans=plans, projected_unique_patients=budget["expected_patients"],
        cost_assumptions=cost_assumptions,
        average_messages_per_patient=average_messages_per_patient,
        stressed_messages_per_patient=stressed_messages_per_patient,
    )
    blocked = []
    if not assumptions_consistent:
        blocked.append("financial_assumptions_mismatch")
    if lead.stage not in _DEMO_STAGES:
        blocked.append("crm_stage_not_ready")
    if not lead.business_contact_permission or not profile.decision_maker_opted_in:
        blocked.append("business_contact_not_permitted")
    if not lead.diagnosed_problem or not lead.readiness_for_pilot:
        blocked.append("commercial_diagnosis_not_ready")
    if budget["review_required"] or economics["all_tiers_need_financial_review"]:
        blocked.append("financial_review_required")
    if result["agenda"]["mock_slots_available"] == 0:
        blocked.append("no_mock_slots")
    if result["acquisition"]["suggested_next_action"] != "oferecer_demo_ficticia_sem_dados_reais":
        blocked.append("demo_offer_not_eligible")
    # This read cannot satisfy any external provider, security or clinical gate.
    production = assess_production_readiness({}, now=now)
    return {
        "clinic_id": clinic_id,
        "mode": "offline_fictional_preflight",
        "fictional_demo_may_be_presented_for_human_review": not blocked,
        "mock_demo_blockers": blocked,
        "proposal_to_contact_sent": False,
        "provider_actions": 0,
        "appointments_created": 0,
        "patients_invoiced": 0,
        "cost_screen": {
            "simulated_plan_recommendation": economics["suggested_plan_for_human_review"],
            "all_tiers_need_review": economics["all_tiers_need_financial_review"],
            "budget_reconciles_with_scenario": assumptions_consistent,
            "simulation_only": True,
            "contract_changed": False,
        },
        "schedule_screen": {
            "fictitious_available_slots": result["agenda"]["mock_slots_available"],
            "requires_external_recheck": True,
            "requires_explicit_separate_confirmation": True,
        },
        "security_screen": {
            "provider_oauth_verified": False,
            "operator_identity_verified": False,
            "tenant_calendar_assertions_checked": True,
        },
        "real_pilot_authorized": False,
        "technical_production_gates_passed": production["passed_count"],
        "technical_production_gates_total": production["total"],
        "requires_human_approval": True,
        "not_external_evidence": True,
    }
