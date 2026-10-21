"""Privacy-minimal owner/manager dashboard combining scheduling + clinic costs.

This is a READ-ONLY offline aggregate for a single clinic and MONTH. It
reuses existing access, cohort suppression, unique-patient billing and internal
messaging-cost reconciliation. No medical, patient or prospect text is read.

Do not use it as a real dashboard endpoint without trusted upstream session
authentication, production isolation, snapshot consistency and LGPD controls.
"""
from __future__ import annotations

from .aggregate_metrics import PeriodTotals
from .billing import BillingLedger
from .billing_close import preview_reconciled_month_close
from .clinic_access import ClinicOperator, guarded_dashboard
from .message_cost_ledger import MessageCostLedger
from .provider_receipts import ProviderReceiptLedger


def read_six_fronts_offline_clinic_dashboard(
        *, operator: ClinicOperator, requested_clinic_id: str,
        totals: PeriodTotals, month: str,
        billing: BillingLedger, receipts: ProviderReceiptLedger,
        internal_costs: MessageCostLedger,
        cost_review: dict, month_complete: bool,
        disputes_resolved: bool, minimum_cohort: int = 10) -> dict:
    """Return aggregate KPIs and reconciliation blockers, never an invoice.

    Authorization is checked FIRST, so an invalid operator cannot infer that
    another clinic has an internal ledger, service counts or a plan.
    """
    # One clinic and owner/manager permission are independently enforced.
    # This checks the caller's attested session; it is not login.
    aggregated = guarded_dashboard(
        operator, requested_clinic_id=requested_clinic_id,
        totals=totals, minimum_cohort=minimum_cohort)
    accounting = preview_reconciled_month_close(
        clinic_id=requested_clinic_id, month=month, billing=billing,
        receipts=receipts, internal_costs=internal_costs,
        cost_review=cost_review, month_complete=month_complete,
        disputes_resolved=disputes_resolved)
    if accounting["clinic_id"] != requested_clinic_id or accounting["month"] != month:
        raise ValueError("Resultado financeiro de outro escopo")
    # Schedule volume and unique service patients are DIFFERENT cohorts.
    # A clinic can have 100 available slots while only 1 patient has been
    # served. Suppress displayed financial/patient figures independently
    # when either cohort is small. This does not change the private ledger,
    # the contract, or the operator's ability to review reconciliation.
    if (type(accounting["patients_unique"]) is not int or
            accounting["patients_unique"] < 0):
        raise ValueError("Contagem de pacientes inválida")
    schedule_suppressed = aggregated["metrics"] is None
    patient_suppressed = accounting["patients_unique"] < minimum_cohort
    suppressed = schedule_suppressed or patient_suppressed
    return {
        "clinic_id": requested_clinic_id,
        "month": month,
        "six_fronts": (
            "security", "appointments", "integrations",
            "billing_internal_costs", "b2b_acquisition",
            "patient_professional_experience"),
        "agenda_metrics_status": aggregated["status"],
        "agenda_metrics": aggregated["metrics"],
        "unique_patients_served_in_mock_month": (
            None if suppressed else accounting["patients_unique"]),
        "simulated_statement_estimate_brl": (
            None if suppressed else accounting["estimated_total_brl"]),
        "internal_cost_used_brl": accounting["internal_cost_used_brl"],
        "internal_budget_brl": accounting["internal_budget_brl"],
        "accounting_ready_for_human_review": accounting["ready_for_human_review"],
        "accounting_blockers": list(accounting["blockers"]),
        "no_message_based_customer_billing": True,
        "subscription_is_one_per_clinic": True,
        "additional_unit_is_unique_patients_served": True,
        "small_patient_cohort_suppressed": suppressed,
        "actual_unique_patient_cohort_below_threshold": patient_suppressed,
        "patient_count_and_estimate_suppressed": suppressed,
        "medical_briefing_included": False,
        "patient_identifiers_included": False,
        "notes_and_exam_text_included": False,
        "operator_authorization_caller_attested_only": True,
        "real_google_or_meta_verified_here": False,
        "real_dashboard_endpoint_provided": False,
        "invoices_issued": 0,
        "provider_messages_sent": 0,
        "real_pilot_authorized": False,
        "simulation_only": True,
    }
