"""Unwired Calendar write candidate: injected transport, no network client.

Trusted callers supply a reviewed test-calendar grant, a durable immutable
intent and a prewrite guard. They MUST claim the intent durably before attempt,
hold the scheduling lock, and persist the outcome before notifying anyone.
After an uncertain write use reconcile(), never retry attempt automatically.
This module supplies neither OAuth, durability, locking nor live approval.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import hashlib
import json
import re
from typing import Callable
from urllib.parse import quote

from .google_oauth_readonly_preflight import _WRITE_SCOPE as WRITE_SCOPE, is_calendar_scope_profile
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}\Z")
_ETAG = re.compile(r'"[\x21\x23-\x7e]{1,200}"\Z')
_BASE = "https://www.googleapis.com/calendar/v3/calendars/"


class CandidateRejected(ValueError):
    """Invalid or unauthorized command; message never includes input values."""


def _aware(value):
    return (isinstance(value, datetime) and value.tzinfo is not None
            and value.utcoffset() is not None)


def _digest(values):
    return hashlib.sha256(json.dumps(values, separators=(",", ":"),
                                    ensure_ascii=True).encode()).hexdigest()


def _instant(value):
    return value.astimezone(timezone.utc).isoformat()


@dataclass(frozen=True)
class TestCalendarGrant:
    """Server-attested binding, NOT evidence that human consent occurred.

    Never construct from untrusted request JSON or serialize this object.
    enabled defaults to false; credentials are deliberately hidden from repr.
    """
    clinic_id: str
    calendar_id: str
    professional_id: str
    unit_id: str
    expires_at: datetime
    token: str = field(repr=False, compare=False)
    scopes: tuple[str, ...] = ()
    enabled: bool = False


@dataclass(frozen=True)
class WriteIntent:
    clinic_id: str
    calendar_id: str
    professional_id: str
    unit_id: str
    booking_id: str
    operation_id: str
    operation: str
    start: datetime
    end: datetime
    expected_etag: str | None = None

    @property
    def event_id(self):
        # Hex is a subset of Google's base32hex alphabet. Booking identity,
        # unlike a request attempt ID, survives remapping/replay/restart.
        return _digest(["nexus-test-v1", self.clinic_id, self.calendar_id,
                        self.booking_id])

    @property
    def owner(self):
        return _digest([self.clinic_id, self.calendar_id, self.professional_id,
                        self.unit_id, self.booking_id])

    @property
    def fingerprint(self):
        return _digest([self.owner, self.operation_id, self.operation,
                        _instant(self.start), _instant(self.end),
                        self.expected_etag])


@dataclass(frozen=True)
class HttpRequest:
    method: str
    url: str
    headers: dict = field(repr=False)
    body: dict | None = None
    timeout_seconds: int = 10


@dataclass(frozen=True)
class HttpResponse:
    status: int
    body: dict | None = field(default=None, repr=False)


@dataclass(frozen=True)
class WriteOutcome:
    state: str  # applied | conflict | rejected | unknown
    reason: str
    event_id: str
    etag: str | None = None
    # This is transport evidence only. No DB commit or patient delivery claimed.


class CalendarWriteCandidate:
    def __init__(self, grant: TestCalendarGrant, *, transport: Callable,
                 clock: Callable, prewrite_check: Callable):
        if type(grant) is not TestCalendarGrant or not all(
                callable(x) for x in (transport, clock, prewrite_check)):
            raise CandidateRejected("Trusted dependencies required")
        self.grant, self.transport = grant, transport
        self.clock, self.prewrite_check = clock, prewrite_check

    def _validate(self, i):
        g = self.grant
        if type(i) is not WriteIntent:
            raise CandidateRejected("Invalid intent")
        for value in (i.clinic_id, i.professional_id, i.unit_id,
                      i.booking_id, i.operation_id):
            if type(value) is not str or not _ID.fullmatch(value):
                raise CandidateRejected("Invalid identifier")
        if (type(i.calendar_id) is not str or not 1 <= len(i.calendar_id) <= 250
                or any(ord(c) < 33 or ord(c) > 126 for c in i.calendar_id)
                or i.calendar_id.lower() in {"primary", "default", "personal", "principal"}):
            raise CandidateRejected("Explicit test calendar required")
        if (i.clinic_id, i.calendar_id, i.professional_id, i.unit_id) != (
                g.clinic_id, g.calendar_id, g.professional_id, g.unit_id):
            raise CandidateRejected("Binding mismatch")
        if (g.enabled is not True or type(g.scopes) is not tuple
                or not is_calendar_scope_profile(g.scopes,write=True) or not _aware(g.expires_at)):
            raise CandidateRejected("Write grant unavailable")
        if (type(g.token) is not str or not 20 <= len(g.token) <= 8192
                or any(ord(c) < 33 or ord(c) > 126 for c in g.token)):
            raise CandidateRejected("Invalid credential")
        if (type(i.operation) is not str or i.operation not in {"create", "reschedule", "cancel"}
                or not _aware(i.start) or not _aware(i.end)
                or not timedelta(0) < i.end - i.start <= timedelta(days=1)):
            raise CandidateRejected("Invalid operation or interval")
        if i.operation == "create":
            if i.expected_etag is not None:
                raise CandidateRejected("Create cannot overwrite an event")
        elif type(i.expected_etag) is not str or not _ETAG.fullmatch(i.expected_etag):
            raise CandidateRejected("Exact event version required")

    def _fresh(self):
        now = self.clock()
        if not _aware(now) or now + timedelta(seconds=30) >= self.grant.expires_at:
            raise CandidateRejected("Credential expired or near expiry")

    def _url(self, i, collection=False):
        base = _BASE + quote(i.calendar_id, safe="") + "/events"
        return base if collection else base + "/" + i.event_id

    def _call(self, i, method, body=None):
        self._fresh()
        headers = {"Authorization": "Bearer " + self.grant.token,
                   "Accept": "application/json"}
        if body is not None:
            headers["Content-Type"] = "application/json"
        if method in {"PATCH", "DELETE"}:
            headers["If-Match"] = i.expected_etag
        url = self._url(i, collection=method == "POST")
        if method != "GET":
            url += "?sendUpdates=none"
        try:
            response = self.transport(HttpRequest(method, url, headers, body))
        except Exception:
            # Never copy provider exceptions, bearer tokens or response text.
            return HttpResponse(0)
        if (type(response) is not HttpResponse or type(response.status) is not int
                or not 100 <= response.status <= 599):
            return HttpResponse(0)
        return response

    def _owned(self, i, event):
        if not isinstance(event, dict):
            return False
        private = event.get("extendedProperties", {})
        private = private.get("private", {}) if isinstance(private, dict) else {}
        return (event.get("id") == i.event_id and isinstance(private, dict)
                and private.get("nexusOwner") == i.owner
                and type(event.get("etag")) is str
                and bool(_ETAG.fullmatch(event["etag"]))
                and event.get("status") == "confirmed"
                and event.get("summary") == "NEXUS - TESTE FICTICIO"
                and event.get("transparency", "opaque") == "opaque"
                and event.get("eventType", "default") == "default"
                and not event.get("attendeesOmitted")
                and not event.get("recurrence") and not event.get("recurringEventId")
                and not event.get("attendees"))

    def _matches(self, i, event):
        if not self._owned(i, event):
            return False
        if event["extendedProperties"]["private"].get("nexusIntent") != i.fingerprint:
            return False
        return self._interval_matches(i, event)

    @staticmethod
    def _interval_matches(i, event):
        try:
            start = datetime.fromisoformat(event["start"]["dateTime"])
            end = datetime.fromisoformat(event["end"]["dateTime"])
            return _aware(start) and _aware(end) and start == i.start and end == i.end
        except (KeyError, TypeError, ValueError):
            return False

    def _out(self, i, state, reason, event=None):
        return WriteOutcome(state, reason, i.event_id,
                            event.get("etag") if isinstance(event, dict) else None)

    def _reconcile(self, i):
        try:
            response = self._call(i, "GET")
        except CandidateRejected:
            return self._out(i, "unknown", "reconciliation_unavailable")
        if i.operation == "cancel":
            # A tombstone/404 cannot establish which operation deleted it, or
            # distinguish lost permissions. No fabricated cancellation receipt.
            return self._out(i, "unknown", "cancellation_needs_review")
        if response.status == 200:
            if self._matches(i, response.body):
                return self._out(i, "applied", "reconciled", response.body)
            return self._out(i, "conflict", "event_mismatch")
        return self._out(i, "unknown", "reconciliation_unavailable")

    def reconcile(self, intent):
        """Read-only reconciliation; even a 404 NEVER triggers another write."""
        self._validate(intent)
        return self._reconcile(intent)

    def attempt(self, i):
        """One mutation at most; runtime must durably claim this attempt first."""
        self._validate(i)
        self._fresh()
        prior = self._call(i, "GET")
        if i.operation != "cancel" and prior.status == 200 and self._matches(i, prior.body):
            return self._out(i, "applied", "already_present", prior.body)
        if i.operation == "create":
            if prior.status == 200:
                return self._out(i, "conflict", "event_mismatch")
            if prior.status != 404:
                return self._out(i, "unknown", "preflight_unavailable")
        else:
            if prior.status != 200:
                return self._out(i, "unknown", "preflight_unavailable")
            if not self._owned(i, prior.body) or prior.body["etag"] != i.expected_etag:
                return self._out(i, "conflict", "event_version_or_owner_changed")
            if i.operation == "cancel" and not self._interval_matches(i, prior.body):
                return self._out(i, "conflict", "cancellation_interval_changed")
        # Caller checks explicit patient confirmation, operator authorization,
        # availability and durable intent ownership inside its scheduling lock.
        # This boolean alone is NOT proof those prerequisites were fulfilled.
        try:
            allowed = self.prewrite_check(i) is True
        except Exception:
            allowed = False
        if not allowed:
            return self._out(i, "rejected", "prewrite_guard_denied")
        try:
            self._fresh()
        except CandidateRejected:
            return self._out(i, "rejected", "credential_expired_before_write")
        body = None
        if i.operation != "cancel":
            body = {"start": {"dateTime": _instant(i.start)},
                    "end": {"dateTime": _instant(i.end)},
                    "extendedProperties": {"private": {
                        "nexusOwner": i.owner, "nexusIntent": i.fingerprint}}}
            if i.operation == "create":
                body.update(id=i.event_id, summary="NEXUS - TESTE FICTICIO",
                            status="confirmed", transparency="opaque")
        method = {"create": "POST", "reschedule": "PATCH", "cancel": "DELETE"}[i.operation]
        response = self._call(i, method, body)
        if method == "DELETE" and response.status == 204 and response.body in (None, {}):
            return self._out(i, "applied", "delete_acknowledged")
        if method != "DELETE" and response.status in {200, 201}:
            if self._matches(i, response.body):
                return self._out(i, "applied", "response_matched", response.body)
            return self._reconcile(i)
        if response.status in {409, 412}:
            # GET may prove our own prior operation, never overwrite new data.
            result = self._reconcile(i)
            if result.state == "applied":
                return result
            return self._out(i, "conflict", "provider_conflict")
        if response.status in {400, 401, 403, 404, 410, 422}:
            return self._out(i, "rejected", "provider_rejected")
        return self._reconcile(i)
