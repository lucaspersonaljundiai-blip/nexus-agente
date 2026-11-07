"""Offline conservative cost ceiling; no live prices, API calls or billing claims.

Rates must be explicitly approved in integer micro-USD per million tokens.
Never infer rates from model names or accept floating-point money.
"""
def worst_case_micro_usd(*, max_input_tokens, max_output_tokens,
                         input_rate_micro_per_million, output_rate_micro_per_million):
    values=(max_input_tokens,max_output_tokens,
            input_rate_micro_per_million,output_rate_micro_per_million)
    if any(type(value) is not int or value <= 0 for value in values):
        raise ValueError("Positive integer token ceilings and approved rates required")
    if max_input_tokens > 100_000 or max_output_tokens > 10_000:
        raise ValueError("Token ceilings exceed pilot safety bounds")
    if input_rate_micro_per_million > 1_000_000_000 or output_rate_micro_per_million > 1_000_000_000:
        raise ValueError("Rate exceeds pilot safety bounds")
    numerator=(max_input_tokens*input_rate_micro_per_million
               +max_output_tokens*output_rate_micro_per_million)
    return (numerator+999_999)//1_000_000
