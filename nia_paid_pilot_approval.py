"""Explicit paid pilot launch gate. Does not make network calls.

A reviewer must supply independently checked facts; boolean values alone\nare not independent evidence of approval. Full automated provider billing\nreconciliation is not required to continue offline development. This file intentionally
cannot enable the paid adapter, inject secrets, or deploy anything.
"""
from dataclasses import dataclass

@dataclass(frozen=True)
class PaidPilotApproval:
    independent_security_review_passed: bool = False
    official_pricing_rechecked: bool = False
    authoritative_budget_db_verified: bool = False
    conservative_prereservation_and_stop_verified: bool = False
    environment_authorized: bool = False
    synthetic_payload_only: bool = False
    approved_limit_micro_usd: int = 5_000_000

    def validate(self):
        required=(
            self.independent_security_review_passed,
            self.official_pricing_rechecked,
            self.authoritative_budget_db_verified,
            self.conservative_prereservation_and_stop_verified,
            self.environment_authorized,
            self.synthetic_payload_only,
        )
        if any(value is not True for value in required):
            raise RuntimeError("Paid pilot not approved: safety gates incomplete")
        if type(self.approved_limit_micro_usd) is not int or not (0 < self.approved_limit_micro_usd <= 5_000_000):
            raise ValueError("Pilot cap exceeds authorized US$5")
        return True
