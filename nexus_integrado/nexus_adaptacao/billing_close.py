"""Human-review monthly statement previews; never invoice or auto-charge.

Receipts alone never create a billable patient. Counts come solely from the
separate service-delivery ledger, whose upstream eligibility must be verified.
"""
from __future__ import annotations
from .billing import BillingLedger
from .provider_receipts import ProviderReceiptLedger
from .message_cost_ledger import MessageCostLedger


def preview_month_close(*, clinic_id: str, month: str, billing: BillingLedger,
                        receipts: ProviderReceiptLedger, cost_review: dict,
                        month_complete: bool, disputes_resolved: bool) -> dict:
    if not isinstance(billing, BillingLedger) or not isinstance(receipts, ProviderReceiptLedger):
        raise TypeError('Fontes contábeis inválidas')
    if type(month_complete) is not bool or type(disputes_resolved) is not bool:
        raise ValueError('Controle contábil inválido')
    if not isinstance(cost_review, dict) or cost_review.get('simulation_only') is not True or type(cost_review.get('review_required')) is not bool:
        raise ValueError('Orçamento não validado')
    # Validate clinic and month in BillingLedger before any separate lookup.
    summary = billing.monthly_summary(clinic_id, month)
    conflicts = receipts.unresolved_conflicts(clinic_id=clinic_id)
    reasons = []
    if not month_complete: reasons.append('month_not_complete')
    if not disputes_resolved: reasons.append('dispute_window_open')
    if conflicts: reasons.append('provider_conflicts')
    if cost_review['review_required']: reasons.append('economics_need_review')
    return {'clinic_id': clinic_id, 'month': month,
            'patients_unique': summary['patients_served'],
            'franchise_notice': summary['franchise_notice'],
            'estimated_total_brl': summary['total_brl'],
            'receipts_conflicts': conflicts,
            'ready_for_human_review': not reasons,
            'blockers': reasons, 'human_approval_still_required': True,
            'invoice_issued': False, 'charged': False, 'simulation_only': True,
            'charges_per_clinic_not_professional': True,
            'count_from_verified_service_ledger_not_receipts': True}


def preview_reconciled_month_close(*, clinic_id: str, month: str,
                                   billing: BillingLedger,
                                   receipts: ProviderReceiptLedger,
                                   internal_costs: MessageCostLedger,
                                   cost_review: dict,
                                   month_complete: bool,
                                   disputes_resolved: bool) -> dict:
    """Fail-closed MONTHLY statement review, not an invoice or production gate.

    This strict opt-in version reconciles patient service counts against the
    separate, clinic-scoped *internal* transport budget. Original monthly
    previews remain available for historical offline compatibility, but new
    workflows should use this gate before proposing manual accounting review.

    An unsettled send reservation, uncertain provider result, unconfigured
    budget or observed cost overrun means the month CANNOT be considered
    reconciled. Provider cost never becomes a customer per-message charge.
    Separate SQLite databases do not provide an atomic multi-ledger snapshot.
    """
    if not isinstance(internal_costs, MessageCostLedger):
        raise TypeError("Ledger de custos internos obrigatório")
    baseline = preview_month_close(
        clinic_id=clinic_id, month=month, billing=billing,
        receipts=receipts, cost_review=cost_review,
        month_complete=month_complete, disputes_resolved=disputes_resolved)
    internal = internal_costs.month_summary(clinic_id=clinic_id, month=month)
    reasons = list(baseline["blockers"])
    if internal["monthly_cap_brl"] is None:
        reasons.append("internal_budget_not_configured")
    if internal["reserved"] > 0:
        reasons.append("unsettled_message_cost_reservations")
    if internal["pending_review"] > 0:
        reasons.append("uncertain_message_costs")
    if internal["over_cap"]:
        reasons.append("internal_cost_overrun")
    return {
        **baseline,
        "ready_for_human_review": not reasons,
        "blockers": reasons,
        "internal_cost_used_brl": internal["used_brl"],
        "internal_budget_brl": internal["monthly_cap_brl"],
        "internal_costs_reconciled": not any(code in reasons for code in (
            "internal_budget_not_configured",
            "unsettled_message_cost_reservations",
            "uncertain_message_costs",
            "internal_cost_overrun")),
        "charges_by_clinic_and_unique_patients_only": True,
        "provider_messages_billed_to_customer": 0,
        "billing_is_a_human_review_preview_only": True,
        "no_invoice_without_additional_authorization": True,
    }
