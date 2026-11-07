"""Offline approved rate policy. No live provider pricing is asserted.

Rates must be reviewed independently and installed as immutable integers.
No caller can supply arbitrary rates through this policy.
"""
from dataclasses import dataclass
from nia_cost_ceiling import worst_case_micro_usd

@dataclass(frozen=True)
class ApprovedRatePolicy:
    model: str
    input_rate_micro_per_million: int
    output_rate_micro_per_million: int
    version: str
    max_input_tokens: int
    max_output_tokens: int

    def __post_init__(self):
        if self.model != "gpt-4.1-mini":
            raise ValueError("Model not approved")
        if not isinstance(self.version,str) or not self.version.strip() or len(self.version)>128:
            raise ValueError("Reviewed rate version required")
        worst_case_micro_usd(
            max_input_tokens=self.max_input_tokens,
            max_output_tokens=self.max_output_tokens,
            input_rate_micro_per_million=self.input_rate_micro_per_million,
            output_rate_micro_per_million=self.output_rate_micro_per_million)

    def ceiling(self, *, model, max_input_tokens, max_output_tokens):
        if model != self.model:
            raise ValueError("Model differs from reviewed rate policy")
        if type(max_input_tokens) is not int or max_input_tokens <= 0 or max_input_tokens > self.max_input_tokens:
            raise ValueError("Input token ceiling outside approved policy")
        if type(max_output_tokens) is not int or max_output_tokens <= 0 or max_output_tokens > self.max_output_tokens:
            raise ValueError("Output token ceiling outside approved policy")
        return worst_case_micro_usd(
            max_input_tokens=max_input_tokens,max_output_tokens=max_output_tokens,
            input_rate_micro_per_million=self.input_rate_micro_per_million,
            output_rate_micro_per_million=self.output_rate_micro_per_million)

# Official GPT-4.1 mini standard text pricing, checked 2026-11-07.
# USD 0.40 input / 1M tokens; USD 1.60 output / 1M tokens.
# Values below are integer micro-USD per 1M tokens.
# Not a billing guarantee; verify again before enabling paid transport.
def official_gpt41_mini_text_policy():
    return ApprovedRatePolicy(
        model="gpt-4.1-mini",
        input_rate_micro_per_million=400_000,
        output_rate_micro_per_million=1_600_000,
        version="openai-model-page-2026-11-07-standard-text",
        max_input_tokens=8_000,
        max_output_tokens=250,
    )
