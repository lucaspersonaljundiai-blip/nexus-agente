"""Frozen, allowlisted fixture contract for the public *fictional* NEXUS demo.

This is not an intake API, live health check for Google/Meta, or evidence of a
production gate. By rejecting every unexpected field and pinning synthetic IDs,
it fails closed when a fixture accidentally contains real clinic/patient data.
Only Python stdlib and immutable demo fixtures are permitted here.
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation
import re

_EXPECTED_FIELDS = frozenset({
    "demo", "calendar", "initial_menu_kind", "day_menu_kind",
    "choice_slot_ids", "first_click_valid", "second_click_performed",
    "briefing_keys", "dashboard_state", "founder_simulated_brl",
    "month_close_blockers", "billable_patients", "messages_sent",
    "google_events_written", "patients_confirmed", "real_leads_contacted",
    "invoices_issued", "external_api_calls",
})
_CALENDAR_FIELDS = frozenset({
    "clinic_id", "available_count", "revision", "provider",
    "calendar_source_is_upstream_attested", "verified_by_google_here",
    "read_only", "requires_fresh_provider_read_before_second_click",
    "booking_performed",
})
_ZERO_FIELDS = (
    "billable_patients", "messages_sent", "google_events_written",
    "patients_confirmed", "real_leads_contacted", "invoices_issued",
    "external_api_calls",
)
_BRIEFING = frozenset({
    "motivo_consulta", "tipo_consulta", "possui_exames", "quais_exames",
})
_ALLOWED_MONTH_BLOCKERS = frozenset({
    "month_not_complete", "dispute_window_open", "provider_conflicts",
    "economics_need_review",
})


def validate_fictional_fixture(document: object) -> dict:
    """Reject all unexpected data, including plausible looking real IDs."""
    if type(document) is not dict or set(document) != _EXPECTED_FIELDS:
        raise ValueError("Campos da demonstração não permitidos")
    if document["demo"] != "offline_fictional_only":
        raise ValueError("Ambiente real não pode ser demonstrado aqui")
    calendar = document["calendar"]
    if type(calendar) is not dict or set(calendar) != _CALENDAR_FIELDS:
        raise ValueError("Campos de agenda inesperados")
    # This deployment has exactly one reviewed, synthetic example.
    if (calendar["clinic_id"] != "clinicA"
            or calendar["revision"] != "v1"
            or calendar["provider"] != "offline_mock"
            or type(calendar["available_count"]) is not int
            or calendar["available_count"] != 1):
        raise ValueError("Agenda não corresponde à amostra fictícia")
    mandatory_flags = {
        "calendar_source_is_upstream_attested": True,
        "verified_by_google_here": False,
        "read_only": True,
        "requires_fresh_provider_read_before_second_click": True,
        "booking_performed": False,
    }
    if any(type(calendar[k]) is not bool or calendar[k] != v
           for k, v in mandatory_flags.items()):
        raise ValueError("Agenda falsamente conectada ou alterável")
    slots = document["choice_slot_ids"]
    if type(slots) is not list or slots != ["slotA"]:
        raise ValueError("IDs de horários não são os exemplos aprovados")
    if any(document[k] != "button" for k in ("initial_menu_kind", "day_menu_kind")):
        raise ValueError("Menu de exemplo inesperado")
    if (type(document["first_click_valid"]) is not bool
            or document["first_click_valid"] is not True
            or type(document["second_click_performed"]) is not bool
            or document["second_click_performed"] is not False):
        raise ValueError("Demonstração não pode confirmar consulta")
    keys = document["briefing_keys"]
    if (type(keys) is not list or len(keys) != 4
            or any(type(k) is not str for k in keys)
            or set(keys) != _BRIEFING):
        raise ValueError("Briefing fora da lista de três informações")
    if document["dashboard_state"] != "aggregate_only":
        raise ValueError("Painel não pode mostrar dados individuais")
    blockers = document["month_close_blockers"]
    if (type(blockers) is not list or not blockers
            or not all(type(x) is str and
            x in _ALLOWED_MONTH_BLOCKERS for x in blockers)
            or len(blockers) != len(set(blockers))
            or not {"month_not_complete", "dispute_window_open"}.issubset(blockers)):
        raise ValueError("Faturamento fictício perdeu bloqueios")
    for field in _ZERO_FIELDS:
        if type(document[field]) is not int or document[field] != 0:
            raise ValueError("Demonstração não pode realizar operações reais")
    price = document["founder_simulated_brl"]
    if type(price) is not str or not re.fullmatch(r"\d{1,5}\.\d{2}", price):
        raise ValueError("Valor simulado inválido")
    try:
        number = Decimal(price)
    except InvalidOperation as exc:
        raise ValueError("Valor simulado inválido") from exc
    if not number.is_finite() or not 0 <= number <= 99999:
        raise ValueError("Valor simulado inválido")
    return document


def build_fictional_overview(document: dict) -> dict:
    """Five-front overview with zero actions and explicitly unverified gates."""
    validated = validate_fictional_fixture(document)
    return {
        "mode": "fictional_readonly_demo",
        "all_data_fictional": True,
        "security": {
            "clinic": "synthetic_only",
            "real_operator_authenticated": False,
            "real_patient_data_accessible": False,
            "production_authorized": False,
        },
        "agenda": {
            "example_slots": validated["calendar"]["available_count"],
            "second_confirmation_required": True,
            "google_events_written": 0,
            "patients_confirmed": 0,
        },
        "integrations": {
            "google_connected": False,
            "whatsapp_connected": False,
            "external_calls": 0,
        },
        "billing": {
            "sample_revenue_brl_not_approved": validated["founder_simulated_brl"],
            "billable_patients": 0,
            "invoices_issued": 0,
            "billing_unit": "clinic_and_unique_patients_served",
            "message_costs_internal_only": True,
        },
        "acquisition": {
            "real_clinics_contacted": 0,
            "consent_required_before_outreach": True,
            "commercial_offer_published": False,
        },
        "real_pilot": {
            "authorized": False,
            "verified_external_gates": 0,
            "external_gates_total": 9,
            "human_and_provider_approval_pending": True,
        },
    }
