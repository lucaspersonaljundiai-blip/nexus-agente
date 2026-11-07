"""Review-only assembly of NIA's one-shot paid transport.

This module deliberately refuses execution until an independent technical
review approves the exact code and an authorized test environment is ready.
It makes no HTTP calls, does not read credentials and does not deploy.
"""
from nia_one_shot_transport import OneShotResponsesTransport
from nia_openai_adapter import NIAOpenAI
from nia_postgres_draft_gate import NIABudgetedDraft
from nia_approved_rate_policy import official_gpt41_mini_text_policy

def prepare_one_shot_for_review(*, connection_factory, limit_micro_usd=5_000_000):
    """Validate assembly without enabling network traffic."""
    if not callable(connection_factory):
        raise ValueError("Dedicated test PostgreSQL connection factory required")
    if type(limit_micro_usd) is not int or not 0 < limit_micro_usd <= 5_000_000:
        raise ValueError("Authorized US$5 cap required")
    policy=official_gpt41_mini_text_policy()
    # Transport construction is gated; never pass explicitly_authorized=True here.
    # The NIA adapter also rejects allow_network=True at this stage.
    return {
        "model":policy.model,
        "rate_policy_version":policy.version,
        "limit_micro_usd":limit_micro_usd,
        "transport_class":OneShotResponsesTransport.__name__,
        "adapter_class":NIAOpenAI.__name__,
        "budget_gate_class":NIABudgetedDraft.__name__,
        "paid_transport_enabled":False,
        "requires_independent_review":True,
    }
