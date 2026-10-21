"""Human-review monthly statement previews; never invoice or auto-charge.

Receipts alone never create a billable patient. Counts come solely from the
separate service-delivery ledger, whose upstream eligibility must be verified.
"""
from __future__ import annotations
from .billing import BillingLedger
from .provider_receipts import ProviderReceiptLedger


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
            'estimated_total_brl': summary['total_brl'],
            'receipts_conflicts': conflicts,
            'ready_for_human_review': not reasons,
            'blockers': reasons, 'human_approval_still_required': True,
            'invoice_issued': False, 'charged': False, 'simulation_only': True,
            'charges_per_clinic_not_professional': True,
            'count_from_verified_service_ledger_not_receipts': True}
