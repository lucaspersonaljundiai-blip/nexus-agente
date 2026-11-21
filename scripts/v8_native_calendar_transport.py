"""Exact native V8 Calendar change transport and shared scheduling exclusion.

This module never grants permission. The caller supplies a current native
change capability, a durably claimed immutable WriteIntent, and fresh signed
patient/professional evidence. V6's GET/POST-only transport is unchanged.
Disabled construction performs no I/O; there are no redirects or retries.
"""
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import re
import threading
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, build_opener

from nexus_integrado.nexus_adaptacao.calendar_write_candidate import (
    CalendarWriteCandidate, HttpRequest, HttpResponse, TestCalendarGrant, WriteIntent,
)
from nexus_integrado.nexus_adaptacao.google_readonly import _NoGoogleRedirect


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError('Duplicate Calendar response field')
    return result


def calendar_lock_key(binding):
    fields = ('clinic_id', 'calendar_id', 'professional_id', 'unit_id')
    values = [binding.get(name) for name in fields]
    if any(type(value) is not str or not 1 <= len(value) <= 250 for value in values):
        raise ValueError('Exact scheduling resource binding required')
    # The external resource is the calendar itself. Different professionals or
    # units sharing that calendar must not acquire independent scheduling locks.
    return 'v8-calendar:' + hashlib.sha256(json.dumps(
        values[1], ensure_ascii=True).encode()).hexdigest()


class NativeCalendarLock:
    """Same owner-held session advisory lock for CREATE and native changes.

    Individual operations still have their own booking lock and durable claim.
    This resource-wide lock also excludes two different bookings competing for
    an overlapping target interval. Failure to acquire never waits or writes.
    """
    def __init__(self, connect, *, enabled=False, authority=lambda: False):
        if not callable(connect) or not callable(authority) or type(enabled) is not bool:
            raise ValueError('Private scheduling lock dependencies required')
        self.connect, self.enabled, self.authority = connect, enabled, authority

    @contextmanager
    def __call__(self, binding):
        if not self.enabled or self.authority() is not True:
            yield False
            return
        conn, acquired, key = None, False, calendar_lock_key(binding)
        try:
            conn = self.connect()
            with conn.cursor() as cur:
                cur.execute('SELECT pg_try_advisory_lock(hashtextextended(%s,0))', (key,))
                acquired = cur.fetchone() == (True,)
            conn.rollback()
            yield acquired and self.authority() is True
        finally:
            if conn is not None:
                try:
                    if acquired:
                        with conn.cursor() as cur:
                            cur.execute('SELECT pg_advisory_unlock(hashtextextended(%s,0))', (key,))
                        conn.rollback()
                finally:
                    conn.close()


class V8GoogleReadHTTPSClient:
    """Strict GET of one bound event; never a mutation capability."""
    def __init__(self, *, grant, event_id, current_authority, clock=None,
                 enabled=False, open_request=None):
        if (type(grant) is not TestCalendarGrant or type(event_id) is not str
                or re.fullmatch(r'[a-z0-9]{5,255}', event_id) is None
                or not callable(current_authority) or type(enabled) is not bool
                or clock is not None and not callable(clock)
                or open_request is not None and not callable(open_request)):
            raise ValueError('Exact native event read capability required')
        self.grant, self.event_id, self.authority = grant, event_id, current_authority
        self.enabled, self.clock, self.opener = enabled, clock or (
            lambda: datetime.now(timezone.utc)), open_request

    def __repr__(self):
        return 'V8GoogleReadHTTPSClient(<private event read capability>)'

    def _current(self):
        return (self.enabled is True and self.grant.enabled is True
            and self.clock() < self.grant.expires_at and self.authority() is True)

    def __call__(self, request):
        try:
            grant = self.grant
            url = ('https://www.googleapis.com/calendar/v3/calendars/'
                   + quote(grant.calendar_id, safe='') + '/events/' + self.event_id)
            headers = {'Authorization': 'Bearer ' + grant.token, 'Accept': 'application/json'}
            if (type(request) is not HttpRequest or not self._current()
                    or request.method != 'GET' or request.url != url
                    or request.headers != headers or request.body is not None
                    or type(request.timeout_seconds) is not int or not 1 <= request.timeout_seconds <= 10
                    or type(grant.token) is not str or re.fullmatch(r'[!-~]{20,8192}', grant.token) is None
                    or type(grant.calendar_id) is not str
                    or grant.calendar_id.casefold() in ('primary','default','personal','principal')
                    or any(ord(c) < 33 or ord(c) > 126 for c in grant.calendar_id)):
                return HttpResponse(0)
            opener = self.opener or build_opener(_NoGoogleRedirect()).open
            with opener(Request(url, method='GET', headers=headers),
                        timeout=request.timeout_seconds) as response:
                status, raw = response.status, response.read(32769)
            if not self._current() or status != 200 or type(raw) is not bytes or len(raw) > 32768:
                return HttpResponse(0)
            body = json.loads(raw, object_pairs_hook=_unique,
                parse_constant=lambda _: (_ for _ in ()).throw(ValueError()))
            return HttpResponse(200, body) if type(body) is dict else HttpResponse(0)
        except HTTPError as error:
            try:
                status = error.code
                error.close()
                return HttpResponse(status if self._current() and status in (400,401,403,404,410,429) else 0)
            except Exception:
                return HttpResponse(0)
        except Exception:
            return HttpResponse(0)


class V8GoogleChangeHTTPSClient:
    """GET and one exact PATCH/DELETE request, never arbitrary HTTP or CREATE.

    The enclosing candidate performs fresh ownership/ETag checks and invokes
    the native admission capability immediately before its mutation. This
    transport rechecks current authority immediately before each network call.
    A revocation during a provider request yields unknown, not a false receipt.
    """
    def __init__(self, *, grant, intent, current_authority, clock=None,
                 enabled=False, open_request=None):
        if (type(grant) is not TestCalendarGrant or type(intent) is not WriteIntent
                or intent.operation not in ('cancel', 'reschedule')
                or not callable(current_authority) or type(enabled) is not bool
                or clock is not None and not callable(clock)
                or open_request is not None and not callable(open_request)):
            raise ValueError('Exact native Calendar change capability required')
        self.grant, self.intent, self.authority = grant, intent, current_authority
        self.enabled, self.clock, self.opener = enabled, clock or (
            lambda: datetime.now(timezone.utc)), open_request
        self._attempt_lock, self._mutation_started = threading.Lock(), False

    def __repr__(self):
        return 'V8GoogleChangeHTTPSClient(<private native change capability>)'

    def _current(self):
        now = self.clock()
        return (self.enabled is True and self.grant.enabled is True
                and type(now) is datetime and now.tzinfo is not None
                and now < self.grant.expires_at and self.authority() is True)

    def _request(self, request):
        i, g = self.intent, self.grant
        # Keep the original scope/token/interval validation even when a caller
        # uses this transport directly instead of going through the candidate.
        validation = CalendarWriteCandidate(g, transport=lambda _: HttpResponse(0),
            clock=self.clock, prewrite_check=lambda _: False)
        validation._validate(i)
        validation._fresh()
        if (type(request) is not HttpRequest or not self._current()
                or type(request.timeout_seconds) is not int
                or not 1 <= request.timeout_seconds <= 10
                or (i.clinic_id, i.calendar_id, i.professional_id, i.unit_id)
                != (g.clinic_id, g.calendar_id, g.professional_id, g.unit_id)):
            return None
        base = ('https://www.googleapis.com/calendar/v3/calendars/'
                + quote(i.calendar_id, safe='') + '/events/' + i.event_id)
        headers = {'Authorization': 'Bearer ' + g.token, 'Accept': 'application/json'}
        if request.method == 'GET':
            if request.url != base or request.headers != headers or request.body is not None:
                return None
            return Request(base, method='GET', headers=headers)
        method = 'DELETE' if i.operation == 'cancel' else 'PATCH'
        if request.method != method or request.url != base + '?sendUpdates=none':
            return None
        from nexus_integrado.nexus_adaptacao.calendar_write_candidate import _ETAG
        if type(i.expected_etag) is not str or not _ETAG.fullmatch(i.expected_etag):
            return None
        headers['If-Match'] = i.expected_etag
        expected, raw = None, None
        if method == 'PATCH':
            expected = {
                'start': {'dateTime': i.start.astimezone(timezone.utc).isoformat()},
                'end': {'dateTime': i.end.astimezone(timezone.utc).isoformat()},
                'extendedProperties': {'private': {
                    'nexusOwner': i.owner, 'nexusIntent': i.fingerprint}},
            }
            headers['Content-Type'] = 'application/json'
            raw = json.dumps(expected, separators=(',', ':'), ensure_ascii=True).encode()
        if request.headers != headers or request.body != expected:
            return None
        return Request(request.url, data=raw, method=method, headers=headers)

    def __call__(self, request):
        try:
            parsed = self._request(request)
            if parsed is None or not self._current():
                return HttpResponse(0)
            if request.method in ('PATCH', 'DELETE'):
                with self._attempt_lock:
                    if self._mutation_started:
                        return HttpResponse(0)
                    self._mutation_started = True
            opener = self.opener or build_opener(_NoGoogleRedirect()).open
            with opener(parsed, timeout=request.timeout_seconds) as response:
                status = response.status
                raw = response.read(32769)
            if not self._current() or type(raw) is not bytes or len(raw) > 32768:
                return HttpResponse(0)
            if request.method == 'DELETE' and status == 204 and not raw:
                return HttpResponse(204)
            if status != 200 or not raw:
                return HttpResponse(0)
            body = json.loads(raw, object_pairs_hook=_unique,
                              parse_constant=lambda _: (_ for _ in ()).throw(ValueError()))
            return HttpResponse(200, body) if type(body) is dict else HttpResponse(0)
        except HTTPError as error:
            try:
                status = error.code
                error.close()
                if not self._current():
                    return HttpResponse(0)
                return HttpResponse(status if status in (
                    400, 401, 403, 404, 409, 410, 412, 422, 429) else 0)
            except Exception:
                return HttpResponse(0)
        except Exception:
            return HttpResponse(0)
