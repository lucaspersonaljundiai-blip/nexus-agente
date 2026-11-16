"""TEST-only bridge to NEXUS's existing CalendarWriteCandidate.

Uses the existing deterministic Google event ID, owner/intent fingerprint and
one-POST candidate. This is a dependency boundary, NOT an OAuth enrollment:
the trusted private host must inject an authorized grant, current consent,
a live lease held across remote I/O and a stable server-approved WriteIntent.
No env credentials, network or provider calls at import. Disabled by default.
"""
import re

from nexus_integrado.nexus_adaptacao.calendar_write_candidate import (
    CalendarWriteCandidate, WriteIntent,
)

_LEASE_REF = re.compile(r"v6-io-[0-9a-f]{48}\Z")
from .v6_independent_booking import Request


class V6CalendarUnavailable(PermissionError):
    """Sanitized error; never expose patient data or provider credentials."""


class V6CalendarCandidateAdapter:
    def __init__(self, candidate, intent_for_request, *, lease_check=None,
                 enabled=False):
        if (type(candidate) is not CalendarWriteCandidate
                or not callable(intent_for_request)
                or type(enabled) is not bool
                or (enabled and not callable(lease_check))):
            raise V6CalendarUnavailable("Trusted Google Calendar boundary required")
        self._candidate = candidate
        self._resolve = intent_for_request
        self._lease_check = lease_check
        self._enabled = enabled

    def _intent(self, req):
        if self._enabled is not True or type(req) is not Request:
            raise V6CalendarUnavailable("V6 Calendar unavailable")
        intent = self._resolve(req)
        if (type(intent) is not WriteIntent or intent.operation != "create"
                or intent.expected_etag is not None
                or (intent.clinic_id, intent.operation_id, intent.booking_id) !=
                   (req.clinic_id, req.operation_ref,
                    req.run_id + ":" + req.operation_ref)):
            raise V6CalendarUnavailable("Server-side V6 mapping mismatch")
        try:
            self._candidate._validate(intent)
        except Exception:
            raise V6CalendarUnavailable("Invalid current TEST calendar grant") from None
        return intent

    def lookup_operation(self, req):
        """Only authenticated GET/404 for deterministic event id allows first POST.

        Errors, 403/5xx and mismatched existing events never authorize WRITE.
        """
        try:
            intent = self._intent(req)
            result = self._candidate._call(intent, "GET")
            if result.status == 404:
                return ("ABSENT_VERIFIED", None)
            if (result.status == 200
                    and self._candidate._matches(intent, result.body)):
                return ("FOUND", intent.event_id)
        except Exception:
            pass
        return ("UNKNOWN", None)

    def verify_operation(self, req, event_id):
        """Independent readback before persisted patient confirmation."""
        try:
            intent = self._intent(req)
            if type(event_id) is not str or event_id != intent.event_id:
                return False
            outcome = self._candidate.reconcile(intent)
            return outcome.state == "applied" and outcome.event_id == event_id
        except Exception:
            return False

    def create_once(self, req, lease_ref):
        """At most one POST after a durable claim and bound live provider lease.

        Create a request-scoped candidate instead of mutating a shared one.
        The current lease is checked again *after* Google's GET, immediately
        before the candidate can issue POST. Revocation or an expired run
        cannot be bypassed by a stale authorization from the earlier GET.
        """
        try:
            intent = self._intent(req)
            if (type(lease_ref) is not str
                    or _LEASE_REF.fullmatch(lease_ref) is None
                    or self._lease_check(req, lease_ref) is not True):
                return None

            def bound_prewrite(check_intent):
                return (check_intent == intent
                        and self._candidate.prewrite_check(check_intent) is True
                        and self._lease_check(req, lease_ref) is True)

            scoped = CalendarWriteCandidate(
                self._candidate.grant, transport=self._candidate.transport,
                clock=self._candidate.clock, prewrite_check=bound_prewrite)
            result = scoped.attempt(intent)
            if result.state == "applied" and result.event_id == intent.event_id:
                return result.event_id
        except Exception:
            pass
        return None
