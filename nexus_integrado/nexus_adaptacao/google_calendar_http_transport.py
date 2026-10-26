"""Opt-in Calendar wire transport; no OAuth, retries or booking durability.

Use only with CalendarWriteCandidate and a caller-attested test-calendar grant.
The response cap (3 MB) and timeout ceiling (15 s) match google_readonly.
Timeout is the socket-operation timeout, not a whole-operation deadline.
No environment credential/proxy discovery; no redirect handling is installed.
"""
from __future__ import annotations

import http.client
import json
import re
import ssl
from urllib.parse import quote, urlsplit

from .calendar_write_candidate import HttpRequest, HttpResponse, TestCalendarGrant, WRITE_SCOPE
from .google_oauth_readonly_preflight import is_calendar_scope_profile

MAX_RESPONSE_BYTES = 3_000_000
MAX_TIMEOUT_SECONDS = 15
_HOST = "www.googleapis.com"
_PREFIX = "https://" + _HOST + "/calendar/v3/calendars/"
_EVENT_ID = re.compile(r"[0-9a-f]{64}\Z")
_ETAG = re.compile(r'"[\x21\x23-\x7e]{1,200}"\Z')


class CalendarTransportError(ValueError):
    """Sanitized failure; a write may already have reached the provider."""


class GoogleCalendarHttpTransport:
    def __init__(self, grant: TestCalendarGrant, *, enabled: bool = False):
        if type(grant) is not TestCalendarGrant:
            raise CalendarTransportError("Trusted calendar grant required")
        self._grant = grant
        self._enabled = enabled

    def _validate(self, request):
        g = self._grant
        if self._enabled is not True or g.enabled is not True or not is_calendar_scope_profile(g.scopes,write=True):
            raise CalendarTransportError("Calendar transport disabled")
        if (type(g.calendar_id) is not str or not 1 <= len(g.calendar_id) <= 250
                or any(ord(c) < 33 or ord(c) > 126 for c in g.calendar_id)
                or g.calendar_id.lower() in {"primary", "default", "personal", "principal"}
                or type(g.token) is not str or not 20 <= len(g.token) <= 8192
                or any(ord(c) < 33 or ord(c) > 126 for c in g.token)):
            raise CalendarTransportError("Invalid calendar grant")
        if (type(request) is not HttpRequest or type(request.method) is not str
                or request.method not in {"GET", "POST", "PATCH", "DELETE"}
                or type(request.url) is not str
                or type(request.timeout_seconds) is not int
                or not 0 < request.timeout_seconds <= MAX_TIMEOUT_SECONDS):
            raise CalendarTransportError("Invalid Calendar request")
        base = _PREFIX + quote(g.calendar_id, safe="") + "/events"
        suffix = "" if request.method == "GET" else "?sendUpdates=none"
        if request.method == "POST":
            valid_url = request.url == base + suffix
        else:
            url = request.url[:-len(suffix)] if suffix and request.url.endswith(suffix) else request.url
            valid_url = (url.startswith(base + "/")
                         and bool(_EVENT_ID.fullmatch(url[len(base) + 1:]))
                         and request.url == url + suffix)
        if not valid_url:
            raise CalendarTransportError("Calendar destination rejected")
        expected = {"Authorization": "Bearer " + g.token, "Accept": "application/json"}
        if request.method in {"POST", "PATCH"}:
            expected["Content-Type"] = "application/json"
        if request.method in {"PATCH", "DELETE"}:
            etag = request.headers.get("If-Match") if type(request.headers) is dict else None
            if type(etag) is not str or not _ETAG.fullmatch(etag):
                raise CalendarTransportError("Exact event version required")
            expected["If-Match"] = etag
        if type(request.headers) is not dict or request.headers != expected:
            raise CalendarTransportError("Calendar headers rejected")
        if request.method in {"POST", "PATCH"}:
            if type(request.body) is not dict:
                raise CalendarTransportError("Calendar body rejected")
            body = json.dumps(request.body, allow_nan=False, separators=(",", ":")).encode("utf-8")
            if len(body) > MAX_RESPONSE_BYTES:
                raise CalendarTransportError("Calendar body exceeds limit")
        else:
            if request.body is not None:
                raise CalendarTransportError("Unexpected Calendar body")
            body = None
        return body

    def __call__(self, request: HttpRequest) -> HttpResponse:
        connection = None
        try:
            body = self._validate(request)
            context = ssl.create_default_context()
            context.check_hostname = True
            context.verify_mode = ssl.CERT_REQUIRED
            # HTTPSConnection does not follow redirects, retry requests, or read
            # proxy/authentication configuration from environment variables.
            connection = http.client.HTTPSConnection(_HOST, 443,
                timeout=request.timeout_seconds, context=context)
            connection.set_debuglevel(0)  # Never inherit header/body debug logging.
            parsed = urlsplit(request.url)
            target = parsed.path + ("?" + parsed.query if parsed.query else "")
            connection.request(request.method, target, body=body, headers=dict(request.headers))
            response = connection.getresponse()
            status = response.status
            if type(status) is not int or not 200 <= status <= 599 or 300 <= status < 400:
                raise CalendarTransportError("Calendar HTTP status rejected")
            if status >= 400:
                # Candidate handles explicit rejection/conflict/uncertainty.
                # Never decode or propagate provider error bodies or headers.
                return HttpResponse(status)
            expected = {"GET": {200}, "POST": {200, 201}, "PATCH": {200}, "DELETE": {204}}
            if status not in expected[request.method]:
                raise CalendarTransportError("Incomplete Calendar response")
            payload = response.read(MAX_RESPONSE_BYTES + 1)
            if len(payload) > MAX_RESPONSE_BYTES:
                raise CalendarTransportError("Calendar response exceeds limit")
            if status == 204:
                if payload:
                    raise CalendarTransportError("Unexpected Calendar response body")
                return HttpResponse(status)
            obj = json.loads(payload)
            if type(obj) is not dict:
                raise CalendarTransportError("Invalid Calendar response")
            return HttpResponse(status, obj)
        except Exception:
            # Preserve uncertainty without exposing tokens, URL or payload.
            raise CalendarTransportError("Calendar transport unavailable or rejected") from None
        finally:
            if connection is not None:
                try:
                    connection.close()
                except Exception:
                    pass
