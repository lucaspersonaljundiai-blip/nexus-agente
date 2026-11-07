"""Review-only assembly of NIA's one-shot paid transport.

This module deliberately refuses execution until an independent technical
review approves the exact code and an authorized test environment is ready.
It makes no HTTP calls, does not read credentials and does not deploy.
"""
import os
from nia_one_shot_transport import OneShotResponsesTransport
from nia_openai_adapter import NIAOpenAI
from nia_postgres_draft_gate import NIABudgetedDraft
from nia_approved_rate_policy import official_gpt41_mini_text_policy
from nia_fixed_pilot_fixture import FIXED_PILOT_INPUT, require_fixed_pilot_input


class FixedFixtureDraftGate(NIABudgetedDraft):
    """First-call gate: reject arbitrary text before reserving or dispatching."""

    def reply(self, message, *, operation_id, reserve_micro_usd, synthetic=False):
        require_fixed_pilot_input(message)
        return super().reply(message, operation_id=operation_id,
                             reserve_micro_usd=reserve_micro_usd,
                             synthetic=synthetic)

    def reply_fixed_fixture(self, *, operation_id, reserve_micro_usd):
        return self.reply(FIXED_PILOT_INPUT, operation_id=operation_id,
                          reserve_micro_usd=reserve_micro_usd, synthetic=True)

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

def build_one_shot_review_candidate(*, connection_factory, technical_approval=False,
                                    limit_micro_usd=5_000_000):
    """Wire transport to PostgreSQL gate; never enable without technical review.

    This prepares an executable candidate but does not invoke the API.
    Independent review must verify the exact SHA and authorized test environment.
    """
    if technical_approval is not True or os.environ.get("NIA_PAID_PILOT_ENV") != "isolated-approved-test":
        raise RuntimeError("Independent review and isolated test environment required")
    if not callable(connection_factory):
        raise ValueError("Test PostgreSQL connection factory required")
    if type(limit_micro_usd) is not int or not 0 < limit_micro_usd <= 5_000_000:
        raise ValueError("Authorized budget cap exceeded")
    transport=OneShotResponsesTransport(explicitly_authorized=True)
    adapter=NIAOpenAI(enabled=True,transport=transport,allow_network=False,
                      synthetic_only=True)
    gate=FixedFixtureDraftGate(adapter=adapter,connection_factory=connection_factory,
                          limit_micro_usd=limit_micro_usd)
    return gate, official_gpt41_mini_text_policy()

