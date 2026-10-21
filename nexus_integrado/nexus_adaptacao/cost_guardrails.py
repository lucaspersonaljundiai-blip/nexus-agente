"""Pre-sales cost risk controls; simulated BRL amounts, no invoices or throttling."""
from __future__ import annotations
from decimal import Decimal, InvalidOperation, ROUND_UP, ROUND_DOWN


def _money(x: object) -> Decimal:
    if isinstance(x, bool):
        raise ValueError("Número inválido")
    try:
        y = Decimal(str(x))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValueError("Número inválido") from exc
    if not y.is_finite() or y < 0:
        raise ValueError("Número inválido")
    return y


def cost_guardrail(*, projected_patients: int, messages_per_patient: object,
                   message_unit_brl: object, ai_unit_brl: object,
                   monthly_cost_ceiling_brl: object) -> dict:
    """Make high-volume/low-margin usage reviewable before paid operation."""
    if type(projected_patients) is not int or not 0 <= projected_patients <= 10000000:
        raise ValueError("Volume inválido")
    messages = _money(messages_per_patient)
    per_msg = _money(message_unit_brl)
    ai = _money(ai_unit_brl)
    ceiling = _money(monthly_cost_ceiling_brl)
    projected = Decimal(projected_patients) * (messages * per_msg + ai)
    q = Decimal(".01")
    conservative_cost = projected.quantize(q, rounding=ROUND_UP)
    conservative_ceiling = ceiling.quantize(q, rounding=ROUND_DOWN)
    return {"projected_variable_cost_brl": str(conservative_cost),
            "cost_ceiling_brl": str(conservative_ceiling),
            "within_ceiling": conservative_cost <= conservative_ceiling,
            "manual_review_required": conservative_cost > conservative_ceiling,
            "assumptions_only": True, "no_live_transport": True,
            "does_not_change_customer_plan": True}
