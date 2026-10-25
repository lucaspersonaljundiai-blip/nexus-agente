"""Fail-closed, offline composition of sender-shape and UX tap evidence.

This is a test witness, not a transport, sender, authorization gate, or runtime
change. Supply the actual, trusted *pure* validate_slot_payload callable from
Skynet's candidate when doing integration review; never infer delivery or consent.
The auditor alone accepts certain malformed IDs, so validate BOTH payloads first.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from typing import Callable
import unicodedata

from nexus_integrado.trinity_ux_tap_audit import TapAudit, audit_slot_flow


@dataclass(frozen=True)
class UXSenderWitness:
    sender_shape_passed: bool
    tap_audit: TapAudit | None
    reason: str

    @property
    def compatible_offline(self) -> bool:
        return self.sender_shape_passed and self.tap_audit is not None and self.reason == "ok"

    @property
    def meets_literal_two_taps(self) -> bool:
        return self.compatible_offline and self.tap_audit.meets_literal_two_taps

    @property
    def meets_two_decisions(self) -> bool:
        return self.compatible_offline and self.tap_audit.meets_two_decisions


def _has_ambiguous_visible_titles(payload: dict) -> bool:
    """Reject visually indistinguishable choices, independently of unique IDs.

    This is a conservative *witness* rule, not a claim about current Meta API
    enforcement. Inspect final displayed titles, not internal slot identities.
    """
    obj = payload["interactive"]
    action = obj["action"]
    if obj["type"] == "button":
        titles = [button["reply"]["title"] for button in action["buttons"]]
    elif obj["type"] == "list":
        titles = [row["title"] for section in action["sections"] for row in section["rows"]]
    else:
        raise ValueError("Unknown interactive kind")
    if any(type(title) is not str for title in titles):
        raise ValueError("Invalid visible title")
    folded = [unicodedata.normalize("NFC", title.strip().casefold()) for title in titles]
    return len(folded) != len(set(folded))


def witness_sender_then_ux(
    offer: dict,
    confirmation: dict,
    *,
    validate_sender: Callable[[dict], None],
    navigation_steps: int = 0,
) -> UXSenderWitness:
    """Check sendable *shape* before counting touches, using one frozen snapshot.

    validate_sender must be Skynet's trusted, side-effect-free, strict payload
    validator, which must return None upon success and raise upon rejection;
    arbitrary stubs cannot prove the real transport's contract. Reject a
    non-None return, exceptions and validator mutation conservatively. Not proof
    of Meta acceptance, successful user interactions, or operational E2E.
    """
    if not callable(validate_sender):
        raise TypeError("Trusted sender validator callable required")
    if type(navigation_steps) is not int or navigation_steps < 0:
        return UXSenderWitness(False, None, "invalid_navigation_steps")
    try:
        frozen_offer, frozen_confirmation = deepcopy(offer), deepcopy(confirmation)
        # Validate distinct copies so the observer cannot silently repair the
        # bytes that will subsequently be counted by the UX auditor.
        for name, payload in (("offer", frozen_offer), ("confirmation", frozen_confirmation)):
            candidate = deepcopy(payload)
            try:
                result = validate_sender(candidate)
            except Exception:
                return UXSenderWitness(False, None, f"{name}_sender_rejected")
            # A bool-returning predicate is not this contract. Without this
            # check, False (a rejection) is silently treated as success.
            if result is not None:
                return UXSenderWitness(False, None, f"{name}_validator_returned_value")
            if candidate != payload:
                return UXSenderWitness(False, None, f"{name}_validator_mutated_payload")
        # A strict sender may accept two different slot IDs with identical
        # visible labels. Never call such a menu UX-compatible offline.
        for name, payload in (("offer", frozen_offer), ("confirmation", frozen_confirmation)):
            if _has_ambiguous_visible_titles(payload):
                return UXSenderWitness(True, None, f"{name}_ambiguous_visible_titles")
        try:
            taps = audit_slot_flow(
                frozen_offer, frozen_confirmation, navigation_steps=navigation_steps
            )
        except Exception:
            return UXSenderWitness(True, None, "ux_audit_rejected")
    except Exception:
        return UXSenderWitness(False, None, "invalid_payload_snapshot")
    return UXSenderWitness(True, taps, "ok")
