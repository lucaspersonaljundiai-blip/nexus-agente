"""Composed six-front NEXUS OFFLINE pre-pilot workflow (NO outward action).

This is an integration gate, not a scheduling worker. It builds its
operational decisions from the existing typed implementations instead of
trusting a set of caller-built readiness booleans. It checks:
  - authorized clinic operator (upstream claims are not actual authentication)
  - CRM consent, funnel stage, unit economics and fictional availability
  - three-field professional briefing without private/history fields
  - month-scoped internal provider-message budget and patient contact consent
  - clickable DAY/TIME/ANY options ONLY when every gate passes

The returned mock menu is not sent. Clicking still needs a signed selection,
new provider availability, a separate confirmation and a protected booking.
No real Meta/Google read, contact, invoice, contract or calendar write here.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from .clinic_access import ClinicOperator
from .five_fronts_preflight import assess_five_fronts_pilot_preflight
from .five_fronts_operational_gate import (
    assess_fictional_patient_offer, assess_fictional_b2b_demo,
)
from .message_cost_ledger import MessageCostLedger
from .lead_pipeline import B2BLead
from .lead_tenant_binding import validate_mock_lead_scope
from .six_fronts_demo_gate import assess_six_fronts_fictional_demo

_REQUIRED = frozenset({
    "clinic_id", "view", "source", "allowed_calendar_ids", "profile",
    "lead", "agenda_totals", "budget", "plans", "cost_assumptions",
    "average_messages_per_patient", "stressed_messages_per_patient", "now",
})
# Never return arbitrary unvalidated reasons containing clinical text or
# patient identifiers; each code is a documented internal enumeration.
_CODES = frozenset({
    "financial_assumptions_mismatch", "crm_stage_not_ready",
    "business_contact_not_permitted", "commercial_diagnosis_not_ready",
    "financial_review_required", "no_mock_slots", "demo_offer_not_eligible",
    "briefing_privacy_separation_invalid",
    "briefing_requires_essential_patient_answers",
    "five_front_preflight_not_ready", "inconsistent_preflight_claim",
    "operator_not_authorized", "patient_contact_not_permitted",
    "verified_cancellation_bridge_required", "cancellation_not_found",
    "cancellation_not_committed", "cancellation_slot_not_in_mock_view",
    "cancellation_slot_not_current", "budget_not_ready",
    "internal_cost_cap_reached", "selected_preference_has_no_mock_slots",
    "crm_not_at_demo_stage", "b2b_contact_not_permitted",
    "pilot_not_qualified", "sales_decision_not_eligible",
    "sales_role_not_authorized",
})


def _clean_codes(codes: object) -> tuple[str, ...]:
    if type(codes) is not list or any(type(c) is not str or c not in _CODES for c in codes):
        raise ValueError("Motivos de bloqueio não verificados")
    return tuple(codes)


def assess_integrated_six_fronts_offline(
        *, fictional_preflight_args: dict[str, Any],
        clinician_briefing_view: dict[str, Any],
        operator: ClinicOperator, internal_cost_ledger: MessageCostLedger,
        month: str, estimated_patient_message_brl: object,
        patient_contact_authorized: bool,
        mock_lead_scope_token: str, mock_lead_scope_secret: bytes,
        priority: str = "day", chosen: str | None = None,
        request_kind: str = "new_booking",
        verified_cancel_bridge=None,
        cancellation_request_id: str | None = None) -> dict[str, Any]:
    """Create a privacy-safe demo verdict across all six workstreams.

    Caller-supplied data must be *fictional*. Uses exact preflight argument
    schema to avoid smuggling unrelated payloads into an operator report.
    This function does not perform a billing close or reserve real send spend.
    """
    if type(fictional_preflight_args) is not dict or (
            set(fictional_preflight_args) != _REQUIRED):
        raise ValueError("Configuração integrada fictícia incompleta")
    if type(internal_cost_ledger) is not MessageCostLedger:
        raise TypeError("Controle de custo interno obrigatório")
    clinic_id = fictional_preflight_args["clinic_id"]
    if type(operator) is not ClinicOperator or operator.clinic_id != clinic_id:
        raise PermissionError("Operador de outra clínica ou não verificado")
    # The joint report includes business decisions. Reception/professional
    # roles cannot use it to read margin or B2B qualification, even in a mock.
    if (operator.role not in ("owner", "manager")
            or not operator.authenticated_upstream
            or not operator.session_fresh_upstream or operator.emergency_paused):
        raise PermissionError("Painel integrado não autorizado")
    if type(patient_contact_authorized) is not bool:
        raise ValueError("Autorização fictícia de contato inválida")
    if request_kind != "new_booking" and request_kind != "cancelled_slot":
        raise ValueError("Fluxo de agendamento não suportado")

    # Validate the typed CRM object before reading its ID. Reject arbitrary
    # objects, lazy properties and forged dictionaries before any other module
    # can interpret their fields. This is not real tenant authentication.
    if type(fictional_preflight_args["lead"]) is not B2BLead:
        raise ValueError("Oportunidade comercial fictícia inválida")

    # A B2B lead itself has no tenant_id. Before looking at qualification,
    # bind its opaque identifier to this clinic with a short-lived mock HMAC.
    # These claims are NOT real tenant authentication or business consent.
    validate_mock_lead_scope(
        token=mock_lead_scope_token, clinic_id=clinic_id,
        lead_id=fictional_preflight_args["lead"].lead_id,
        now=fictional_preflight_args["now"], secret=mock_lead_scope_secret)

    base = assess_five_fronts_pilot_preflight(**fictional_preflight_args)
    sixth = assess_six_fronts_fictional_demo(
        five_front_preflight=base, clinician_briefing_view=clinician_briefing_view)
    sales = assess_fictional_b2b_demo(
        operator=operator, clinic_id=clinic_id,
        profile=fictional_preflight_args["profile"],
        lead=fictional_preflight_args["lead"],
        agenda=fictional_preflight_args["agenda_totals"],
        financial_budget=fictional_preflight_args["budget"])
    offers = assess_fictional_patient_offer(
        operator=operator, clinic_id=clinic_id,
        view=fictional_preflight_args["view"],
        source=fictional_preflight_args["source"],
        allowed_calendar_ids=fictional_preflight_args["allowed_calendar_ids"],
        ledger=internal_cost_ledger,
        now=fictional_preflight_args["now"], month=month,
        expected_message_cost_brl=estimated_patient_message_brl,
        contact_authorized=patient_contact_authorized,
        request_kind=request_kind,
        priority=priority, chosen=chosen,
        verified_cancel_bridge=verified_cancel_bridge,
        cancellation_request_id=cancellation_request_id,
    )
    errors = _clean_codes(sixth["blockers"])
    sales_errors = _clean_codes(sales["blockers"])
    patient_errors = _clean_codes(offers["blockers"])
    problems = tuple(dict.fromkeys((*errors, *sales_errors, *patient_errors)))
    ready = (not problems and
             sixth["fictional_six_front_demo_ready_for_human_review"] is True and
             sales.get("fictional_demo_may_be_reviewed") is True and
             offers.get("fictional_options_may_be_displayed") is True)
    # Never return mock menus, financial figures or private clinical text on
    # an inconsistent verdict. Readiness is HUMAN REVIEW only, never send.
    return {
        "workstreams": sixth["six_fronts"],
        "fictional_integrated_review_ready": bool(ready),
        "blockers": list(problems),
        "mock_poll": offers["mock_menu"] if ready else None,
        "patient_preference": priority,
        "three_field_briefing_valid": sixth["briefing_exactly_three_fields"],
        "briefing_answers_complete": sixth["essential_clinician_briefing_complete"],
        "b2b_demo_consented": sales.get("fictional_demo_may_be_reviewed") is True,
        "b2b_lead_bound_to_same_mock_clinic": True,
        "b2b_lead_binding_is_not_real_consent": True,
        "internal_budget_checked_not_reserved": True,
        "one_subscription_per_clinic": True,
        "billable_unit": "unique_patients_served_not_messages_or_professionals",
        "clinical_text_or_contact_in_report": False,
        "messages_sent": 0, "patients_billed": 0,
        "google_events_written": 0, "business_contacts_sent": 0,
        "contracts_created": 0, "invoices_issued": 0,
        "booking_performed": False, "real_pilot_authorized": False,
        "requires_provider_refresh_before_booking": True,
        "requires_separate_booking_confirmation": True,
        "human_approval_required": True,
        "simulation_only": True,
    }
