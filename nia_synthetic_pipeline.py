"""End-to-end synthetic NIA draft entrypoint: route -> budget -> draft.

No outbound WhatsApp, calendar, real patient data, or paid network transport.
Sensitive/scheduling messages are routed before any budget reservation.
"""
from nia_pilot_bridge import prepare_pilot_response
from nia_postgres_draft_gate import NIABudgetedDraft
from nia_approved_rate_policy import ApprovedRatePolicy

def prepare_budgeted_synthetic_draft(message, *, adapter, connection_factory,
                                     policy, operation_id,
                                     max_input_tokens, limit_micro_usd=5_000_000):
    """Single entrypoint for an offline, synthetic, budgeted draft."""
    if not isinstance(message, str) or not message.strip() or len(message)>2000:
        raise ValueError("Invalid synthetic message")
    if not isinstance(policy, ApprovedRatePolicy):
        raise ValueError("Reviewed rate policy required")
    if not isinstance(operation_id, str) or not operation_id or len(operation_id)>128:
        raise ValueError("Unique operation ID required")
    if not callable(getattr(adapter, "reply", None)):
        raise ValueError("Draft adapter required")
    gate = NIABudgetedDraft(adapter=adapter, connection_factory=connection_factory,
                            limit_micro_usd=limit_micro_usd)
    class BudgetedAdapter:
        def reply(self, text):
            return gate.reply_with_policy(
                text, operation_id=operation_id, policy=policy, synthetic=True,
                max_input_tokens=max_input_tokens, max_output_tokens=250)
    return prepare_pilot_response(message, adapter=BudgetedAdapter(),
                                  consent=True, synthetic_only=True)

def prepare_official_rate_synthetic_draft(message, *, adapter, connection_factory,
                                          operation_id, max_input_tokens,
                                          limit_micro_usd=5_000_000):
    """Convenience offline entrypoint with versioned GPT-4.1 mini text rates."""
    from nia_approved_rate_policy import official_gpt41_mini_text_policy
    return prepare_budgeted_synthetic_draft(
        message, adapter=adapter, connection_factory=connection_factory,
        policy=official_gpt41_mini_text_policy(), operation_id=operation_id,
        max_input_tokens=max_input_tokens, limit_micro_usd=limit_micro_usd)
