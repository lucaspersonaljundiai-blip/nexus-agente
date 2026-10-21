"""Decision-only five-fronts NEXUS gates for a fictional multi-specialty clinic.

This module connects existing calendar provenance, interactive menus, operator
authorization, monthly *internal* messaging budgets and consent-based B2B sales
without opening any network channel. All caller assertions are untrusted for
production; no patient, booking, message, payment or lead is changed here.

This is *not* a live transport policy. Real sending remains denied regardless
of any result returned by this module. Concurrent calendar changes, worker
locks, verified provider identity, LGPD and production OAuth are external gates.
"""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo

from .aggregate_metrics import PeriodTotals
from .availability_contract import (
    CalendarView, preference_options, slots_for_choice,
)
from .calendar_source_gate import CalendarSource, prepare_readonly_offer
from .cancel_bridge import CancelBridge
from .cascade import CascadeEngine
from .clinic_access import ClinicOperator
from .lead_pipeline import B2BLead
from .lead_qualification import ClinicProfile
from .message_cost_ledger import MessageCostLedger, _micros
from .pilot_decision import decide_fictional_pilot


_ZONE = ZoneInfo("America/Sao_Paulo")
_DEMO_CRM_STAGES = frozenset({
    "diagnosis_completed", "pilot_proposed", "pilot_agreed",
})
_ALLOWED_CLINIC_ROLES = frozenset({"owner", "manager", "reception"})


def _checked_money(value: object) -> Decimal:
    micros = _micros(value, allow_zero=False, maximum=Decimal("10000"))
    return Decimal(micros) / Decimal("1000000")


def _operator_for_clinic(operator: ClinicOperator, clinic_id: str) -> bool:
    if not isinstance(operator, ClinicOperator):
        raise PermissionError("Operador autorizado obrigatório")
    if operator.clinic_id != clinic_id:
        raise PermissionError("Clínica solicitada diferente do operador")
    return bool(operator.authenticated_upstream and operator.session_fresh_upstream
                and not operator.emergency_paused
                and operator.role in _ALLOWED_CLINIC_ROLES)


def assess_fictional_patient_offer(*, operator: ClinicOperator,
                                  clinic_id: str, view: CalendarView,
                                  source: CalendarSource,
                                  allowed_calendar_ids: tuple[str, ...],
                                  ledger: MessageCostLedger, now: datetime,
                                  month: str, expected_message_cost_brl: object,
                                  contact_authorized: bool,
                                  request_kind: str = "new_booking",
                                  priority: str = "day",
                                  chosen: str | None = None,
                                  verified_cancel_bridge: CancelBridge | None = None,
                                  cancellation_request_id: str | None = None) -> dict:
    """Show fictional click options only after fail-closed checks.

    - All data must be synthetic; an asserted Google source is rejected.
    - No patient identity or clinical information is accepted.
    - Caller-attested calendar/identity/consent are NEVER real send authority.
    - Budget is read without a reservation: no atomic provider-send guarantee.
    """
    if not isinstance(clinic_id, str) or not clinic_id or len(clinic_id) > 128:
        raise ValueError("Clínica inválida")
    if not isinstance(ledger, MessageCostLedger):
        raise TypeError("Controlador de custo obrigatório")
    if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("Horário com fuso obrigatório")
    if not isinstance(month, str) or month != now.astimezone(_ZONE).strftime("%Y-%m"):
        raise ValueError("Mês da clínica não corresponde ao relógio")
    if type(contact_authorized) is not bool:
        raise ValueError("Autorização de contato inválida")
    if request_kind not in {"new_booking", "cancelled_slot"}:
        raise ValueError("Tipo de oportunidade desconhecido")
    if priority not in {"day", "time", "any"}:
        raise ValueError("Preferência desconhecida")
    if chosen is not None and (not isinstance(chosen, str) or len(chosen) > 40):
        raise ValueError("Escolha incorreta")
    estimate = _checked_money(expected_message_cost_brl)
    if not isinstance(view, CalendarView) or not isinstance(source, CalendarSource):
        raise TypeError("Agenda e origem tipadas são obrigatórias")
    if source.provider != "offline_mock":
        raise PermissionError("Somente agenda fictícia é aceita neste fluxo")
    if not _operator_for_clinic(operator, clinic_id):
        return _blocked("operator_not_authorized")
    if not contact_authorized:
        return _blocked("patient_contact_not_permitted")
    if request_kind == "cancelled_slot":
        # A label "cancelled_slot" must never turn an uncommitted cancellation
        # into an apparent free slot. Read the durable MOCK cancellation journal
        # and the current local occupancy, rather than trusting a caller-built
        # progress dataclass or a claimed callback status.
        if type(verified_cancel_bridge) is not CancelBridge:
            return _blocked("verified_cancellation_bridge_required")
        if verified_cancel_bridge.clinic != clinic_id:
            raise PermissionError("Cancelamento pertence a outra clínica")
        if (not isinstance(cancellation_request_id, str) or
                not cancellation_request_id.strip() or
                len(cancellation_request_id) > 128):
            raise ValueError("Requisição de cancelamento inválida")
        try:
            progress = verified_cancel_bridge.status(cancellation_request_id)
        except LookupError:
            return _blocked("cancellation_not_found")
        if (progress.status != "confirmed" or
                not progress.freed_slot_id or
                not progress.booking_id or
                progress.demo_only is not True or
                progress.google_written is not False):
            return _blocked("cancellation_not_committed")
        candidate = next((slot for slot in view.slots
                          if slot.slot_id == progress.freed_slot_id), None)
        if candidate is None:
            return _blocked("cancellation_slot_not_in_mock_view")
        actual_agenda = verified_cancel_bridge._agenda()
        with actual_agenda.lock:
            local = actual_agenda.slots.get(progress.freed_slot_id)
            # The view cannot invent an available time, identity or duration
            # different from the local mock cancellation's current slot.
            if (local is None or local.start != candidate.begins_at or
                    local.end != candidate.ends_at or
                    local.professional_id != candidate.professional_id or
                    CascadeEngine.attach_existing_transaction(
                        actual_agenda)._physical_status(
                            progress.freed_slot_id, now) != "available"):
                return _blocked("cancellation_slot_not_current")
        # The caller's full calendar can also contain unrelated options
        # (including slots booked locally since the external view was taken).
        # A recovery offer is tied to ONE confirmed cancellation; do not
        # accidentally publish unchecked alternative slots in that menu.
        # Other options require independent per-slot authorization elsewhere.
        view = CalendarView(view.clinic_id, view.fetched_at, (candidate,))
    elif verified_cancel_bridge is not None or cancellation_request_id is not None:
        raise ValueError("Comprovante de cancelamento só no fluxo de vaga recuperada")
    calendar = prepare_readonly_offer(
        view, source, clinic_id=clinic_id,
        allowed_calendar_ids=allowed_calendar_ids, now=now)
    if calendar["available_count"] == 0:
        return _blocked("no_mock_slots")
    summary = ledger.month_summary(clinic_id=clinic_id, month=month)
    if (summary["monthly_cap_brl"] is None or
            summary["over_cap"] or summary["pending_review"] > 0):
        return _blocked("budget_not_ready")
    try:
        remaining = Decimal(summary["remaining_brl"])
    except (InvalidOperation, TypeError) as exc:
        raise ValueError("Orçamento inválido") from exc
    if remaining < estimate:
        return _blocked("internal_cost_cap_reached")
    if priority == "any":
        if chosen not in (None, "priority.any"):
            raise ValueError("Escolha livre inválida")
        menu = slots_for_choice(view, now=now, mode="any", chosen="priority.any")
    elif chosen is None:
        menu = preference_options(view, now=now, mode=priority)
    else:
        # These existing contracts reject forged day/time IDs and stale slots.
        menu = slots_for_choice(view, now=now, mode=priority, chosen=chosen)
    if menu.get("kind") == "no_availability":
        return _blocked("selected_preference_has_no_mock_slots")
    return {
        "mock_menu": menu,
        "fictional_options_may_be_displayed": True,
        "blockers": [],
        "request_kind": request_kind,
        "confirmed_mock_vacancy_rechecked": request_kind == "cancelled_slot",
        "offer_scope_is_exactly_one_recovered_vacancy": request_kind == "cancelled_slot",
        "does_not_prove_google_cancellation": True,
        "agenda_provider": "offline_mock",
        "calendar_read_is_caller_attested": True,
        "calendar_must_be_refreshed_before_booking": True,
        "separate_explicit_booking_confirmation_required": True,
        "budget_remaining_brl": summary["remaining_brl"],
        "estimated_message_cost_brl": str(estimate),
        "budget_checked_not_reserved": True,
        "clinic_subscription_unit": "one_clinic_plus_unique_patients_served",
        "messages_charged_to_clinic": False,
        "real_contact_permitted_by_this_module": False,
        "outbound_messages_sent": 0,
        "google_events_written": 0,
        "patients_billed": 0,
        "not_production_ready": True,
        "simulation_only": True,
    }


def _blocked(reason: str) -> dict:
    """Don't leak partial menus, customer details or cost when any gate blocks."""
    return {
        "fictional_options_may_be_displayed": False, "mock_menu": None,
        "blockers": [reason],
        "real_contact_permitted_by_this_module": False,
        "outbound_messages_sent": 0,
        "google_events_written": 0,
        "patients_billed": 0,
        "not_production_ready": True,
        "simulation_only": True,
    }


def assess_fictional_b2b_demo(*, operator: ClinicOperator,
                              clinic_id: str, profile: ClinicProfile,
                              lead: B2BLead, agenda: PeriodTotals,
                              financial_budget: dict) -> dict:
    """Separate clinic-sales decision: never interpret leads as patients."""
    if not _operator_for_clinic(operator, clinic_id):
        return _blocked("operator_not_authorized")
    if operator.role not in {"owner", "manager"}:
        return _blocked("sales_role_not_authorized")
    if not isinstance(financial_budget, dict) or any(
        financial_budget.get(flag) is not True for flag in (
            "simulation_only", "does_not_invoice",
            "human_approval_required", "doctors_not_priced_separately",
        )
    ):
        raise ValueError("Orçamento comercial fictício obrigatório")
    if not isinstance(lead, B2BLead) or not isinstance(profile, ClinicProfile):
        raise TypeError("CRM inválido")
    if not isinstance(agenda, PeriodTotals):
        raise TypeError("Agregados inválidos")
    evaluation = decide_fictional_pilot(
        profile=profile, lead=lead, agenda=agenda, budget=financial_budget)
    reasons = []
    if lead.stage not in _DEMO_CRM_STAGES:
        reasons.append("crm_not_at_demo_stage")
    if not lead.business_contact_permission or not profile.decision_maker_opted_in:
        reasons.append("b2b_contact_not_permitted")
    if not lead.diagnosed_problem or not lead.readiness_for_pilot:
        reasons.append("pilot_not_qualified")
    if financial_budget["review_required"]:
        reasons.append("financial_review_required")
    if evaluation["suggested_next_action"] != "oferecer_demo_ficticia_sem_dados_reais":
        reasons.append("sales_decision_not_eligible")
    return {
        "fictional_demo_may_be_reviewed": not reasons,
        "blockers": reasons,
        "score_is_hypothesis": True,
        "possible_priority": evaluation["priority"],
        "only_public_or_business_aggregate_inputs": True,
        "clinic_subscription_unit": "one_clinic_plus_unique_patients_served",
        "provider_messages_sent": 0,
        "business_contacts_sent": 0,
        "contracts_created": 0,
        "patient_data_accessed": False,
        "production_approved": False,
        "human_review_required": True,
        "simulation_only": True,
    }
