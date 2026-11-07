"""Offline-only NIA draft budget gate backed by the PostgreSQL contract.

No paid network transport. Reservations are conservative and never refunded.
This module does not enable real patient traffic or OpenAI calls.
"""
from nia_postgres_budget_contract import reserve_postgres_atomic, claim_draft_once
from nia_approved_rate_policy import ApprovedRatePolicy

class NIABudgetedDraft:
    def __init__(self, *, adapter, connection_factory, limit_micro_usd=5_000_000):
        if adapter is None or not callable(getattr(adapter, "reply", None)):
            raise ValueError("Draft adapter required")
        if not callable(connection_factory):
            raise ValueError("PostgreSQL connection factory required")
        if type(limit_micro_usd) is not int or limit_micro_usd <= 0:
            raise ValueError("Invalid budget limit")
        self.adapter = adapter
        self.connection_factory = connection_factory
        self.limit_micro_usd = limit_micro_usd
        self._used_operations = set()

    def reply_with_policy(self, message, *, operation_id, policy, synthetic=False,
                          max_input_tokens, max_output_tokens):
        if not isinstance(policy, ApprovedRatePolicy):
            raise ValueError("Reviewed rate policy object required")
        if getattr(self.adapter, "model", None) != policy.model:
            raise ValueError("Adapter model differs from approved policy")
        # The current adapter hardcodes max_output_tokens=250.
        # A different ceiling would under-reserve or misrepresent the request.
        if max_output_tokens != 250:
            raise ValueError("Approved output ceiling must match adapter payload")
        # Offline upper bound for UTF-8 input; includes system instructions.
        # This is deliberately conservative, not a provider token count.
        from nia_openai_adapter import DEFAULT_INSTRUCTIONS
        if not isinstance(message, str) or not message.strip() or len(message)>4000:
            raise ValueError("Invalid message")
        input_bytes = len(message.encode("utf-8")) + len(DEFAULT_INSTRUCTIONS.encode("utf-8"))
        if max_input_tokens < input_bytes:
            raise ValueError("Input ceiling smaller than conservative UTF-8 bound")
        reserve = policy.ceiling(model=policy.model,
                                 max_input_tokens=max_input_tokens,
                                 max_output_tokens=max_output_tokens)
        return self.reply(message, operation_id=operation_id,
                          reserve_micro_usd=reserve, synthetic=synthetic)

    def reply(self, message, *, operation_id, reserve_micro_usd, synthetic=False):
        if synthetic is not True:
            raise ValueError("Synthetic pilot only")
        if not isinstance(message, str) or not message.strip() or len(message)>4000:
            raise ValueError("Invalid message")
        if type(reserve_micro_usd) is not int or reserve_micro_usd <= 0:
            raise ValueError("Positive worst-case reservation required")
        # The caller must supply a conservative worst-case amount calculated
        # independently. No pricing estimate is invented by this gate.
        # A replay of the same operation_id could otherwise generate a second
        # draft against a single reservation. This gate is strictly single-use.
        # Durable dispatch state is needed before any paid transport is enabled.
        if not isinstance(operation_id, str) or not operation_id or len(operation_id) > 128:
            raise ValueError("Unique operation ID required")
        if operation_id in self._used_operations:
            raise RuntimeError("Duplicate draft operation blocked")
        self._used_operations.add(operation_id)
        reserve_postgres_atomic(
            self.connection_factory, operation_id=operation_id,
            amount_micro_usd=reserve_micro_usd,
            limit_micro_usd=self.limit_micro_usd)
        claim_draft_once(self.connection_factory, operation_id=operation_id)
        # Only after durable reservation and single-use claim; failures retain both.
        return self.adapter.reply(message, synthetic=True)
