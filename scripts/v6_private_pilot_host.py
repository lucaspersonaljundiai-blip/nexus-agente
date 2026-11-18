"""Single-step V6 pilot host for a trusted PRIVATE operator/worker.

Wires already validated durable components into a finite two-click lifecycle.
This module does NOT bootstrap credentials, create a run, expose HTTP routes,
read environment variables, migrate SQL or start anything on import.

The external private host must inject an enrolled V6PrivatePilotComposition,
call start_once separately with authenticated operator approval, and schedule
tick_once only for the intended V6 test run. No V5 resources are accessed.
"""
from dataclasses import dataclass
from enum import Enum
import re

from .v6_private_pilot_composition import V6PrivatePilotComposition
from .v6_independent_booking import Outcome

_REF = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}\Z")


class Tick(str, Enum):
    DENIED = "DENIED"
    NO_ACTIVE_OFFER = "NO_ACTIVE_OFFER"
    SLOT_SEND_ATTEMPTED = "SLOT_SEND_ATTEMPTED"
    CONFIRM_PROMPT_ATTEMPTED = "CONFIRM_PROMPT_ATTEMPTED"
    BOOKING_CONFIRMED_RECEIPT_ATTEMPTED = "BOOKING_CONFIRMED_RECEIPT_ATTEMPTED"
    BOOKING_PENDING_NO_RETRY = "BOOKING_PENDING_NO_RETRY"
    BOOKING_DENIED = "BOOKING_DENIED"
    RECEIPT_ONLY_ATTEMPTED = "RECEIPT_ONLY_ATTEMPTED"


@dataclass(frozen=True)
class V6StepResult:
    step: Tick
    # Sanitized categorical outcome. Never expose IDs, phones or provider
    # errors through this worker's return value/log.
    detail: str


class V6PrivatePilotHost:
    """Drive one state transition per authorized invocation.

    OFFERED -> attempt SLOT send (no Calendar)
    SELECTED -> attempt CONFIRM prompt (no Calendar)
    CONFIRMED -> execute Google booking once, then attempt RECEIPT only when
                 a durable, read-back booking result is CONFIRMED
    Expired offer -> receipt-only path; cannot reopen Google CREATE

    Sending state is tracked in the durable Meta outbox. A repeated tick
    never retries a previous Meta POST, even if its outcome is UNKNOWN.
    """

    def __init__(self, composition, *, offer_ref, current_operator_authority,
                 current_stop_authority=None, enabled=False):
        if (type(composition) is not V6PrivatePilotComposition
                or composition._enabled is not True
                or composition._menu_sender is None
                or type(offer_ref) is not str or not _REF.fullmatch(offer_ref)
                or composition._executor._offer_ref != offer_ref
                or not callable(current_operator_authority)
                or (current_stop_authority is not None
                    and not callable(current_stop_authority))
                or type(enabled) is not bool):
            raise PermissionError("Private V6 host unavailable")
        self._pilot = composition
        self._offer_ref = offer_ref
        self._authority = current_operator_authority
        self._stop_authority = current_stop_authority
        self._enabled = enabled

    def _approved(self):
        try:
            return (self._enabled is True
                    and self._pilot._enabled is True
                    and self._authority(
                        self._pilot._run._binding,
                        self._offer_ref) is True)
        except Exception:
            return False

    @staticmethod
    def _meta_attempt(outcome):
        # A second attempt must not happen even if previous transport failed.
        return (outcome if outcome in (
            "ACCEPTED_BY_META", "ALREADY_ATTEMPTED",
            "REJECTED_NO_RETRY", "UNKNOWN_NO_RETRY",
            "DENIED_NO_RETRY", "DENIED")
            else "UNKNOWN_NO_RETRY")

    def start_once(self):
        """Explicit private operation. Never invoked by tick or a webhook."""
        if not self._approved():
            return "DENIED"
        return self._pilot.start_once()

    def hold_once(self):
        """Contain with separate STOP authority; controller rechecks under lock.

        Revoked START authority must not prevent an authorized containment.
        Missing STOP authority denies; this never retries remote effects.
        """
        try:
            approved = (self._enabled is True
                        and self._pilot._enabled is True
                        and self._stop_authority is not None
                        and self._stop_authority(
                            self._pilot._run._binding,
                            self._offer_ref) is True)
        except Exception:
            approved = False
        if not approved:
            return "DENIED"
        return self._pilot.hold_once()

    def tick_once(self, *, defer_receipt=False):
        """One bounded, authorized action. No infinite polling or autoplay."""
        if not self._approved():
            return V6StepResult(Tick.DENIED, "GATE_CLOSED")
        try:
            snapshot = self._pilot._offers.current(self._offer_ref)
            if snapshot is None:
                # A past *confirmed* booking can receive its final notification
                # after offer expiry, but may NOT reach Calendar CREATE here.
                receipt = self._pilot._offers.confirmed_for_receipt(self._offer_ref)
                if receipt is None or receipt.state != "CONFIRMED":
                    return V6StepResult(Tick.NO_ACTIVE_OFFER, "NOT_READY")
                if defer_receipt:
                    return V6StepResult(Tick.NO_ACTIVE_OFFER, "NOT_READY")
                if not self._approved():
                    return V6StepResult(Tick.DENIED, "GATE_CLOSED")
                return V6StepResult(
                    Tick.RECEIPT_ONLY_ATTEMPTED,
                    self._meta_attempt(self._pilot.send_booking_receipt_once(
                        self._offer_ref)))
            if snapshot.state == "OFFERED":
                if not self._approved():
                    return V6StepResult(Tick.DENIED, "GATE_CLOSED")
                return V6StepResult(
                    Tick.SLOT_SEND_ATTEMPTED,
                    self._meta_attempt(self._pilot.send_slots_once(
                        self._offer_ref)))
            if snapshot.state == "SELECTED":
                if not self._approved():
                    return V6StepResult(Tick.DENIED, "GATE_CLOSED")
                return V6StepResult(
                    Tick.CONFIRM_PROMPT_ATTEMPTED,
                    self._meta_attempt(self._pilot.send_confirmation_once(
                        self._offer_ref)))
            if snapshot.state == "CONFIRMED":
                if not self._approved():
                    return V6StepResult(Tick.DENIED, "GATE_CLOSED")
                result = self._pilot.process_confirmed_once()
                if result is Outcome.CONFIRMED:
                    if not self._approved():
                        return V6StepResult(Tick.DENIED, "GATE_CLOSED")
                    if defer_receipt:
                        return 'BOOKING_VERIFIED'
                    return V6StepResult(
                        Tick.BOOKING_CONFIRMED_RECEIPT_ATTEMPTED,
                        self._meta_attempt(
                            self._pilot.send_booking_receipt_once(
                                self._offer_ref)))
                if result is Outcome.PENDING:
                    return V6StepResult(Tick.BOOKING_PENDING_NO_RETRY, "UNKNOWN")
                return V6StepResult(Tick.BOOKING_DENIED, "NOT_CONFIRMED")
            return V6StepResult(Tick.DENIED, "BAD_STATE")
        except Exception:
            # A provider call may already have occurred. Do not retry or
            # claim success after an exception.
            return V6StepResult(Tick.BOOKING_PENDING_NO_RETRY, "UNKNOWN")

