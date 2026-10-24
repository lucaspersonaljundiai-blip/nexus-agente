"""Default-off HTTP transport for PR64's fictitious CREATE candidate only.

No OAuth, refresh, grants, provider retries, redirects, ambient proxies or runtime
wiring. GET reconciles the exact event ID; POST uses sendUpdates=none. PATCH and
DELETE remain outside this CREATE integration. A transport result is never a
booking confirmation; timeout/malformed results remain unknown to the candidate.

Socket operations have short timeouts, body reads additionally have a monotonic
budget and byte limit. OS DNS lookup/header/chunk-framing trickle are NOT hard wall-clock
bounded by stdlib; the host still needs an independently enforced total deadline.
"""
from datetime import datetime, timedelta, timezone
import http.client
import json
import re
import ssl
import time
from urllib.parse import quote, unquote, urlsplit

_HOST = 'www.googleapis.com'
_PREFIX = '/calendar/v3/calendars/'
_HEX = re.compile(r'[0-9a-f]{64}\Z')
_MAX_BODY = 262144


class CalendarTransportUnavailable(ValueError):
    """Fixed message only; never include bearer, URL, body or upstream errors."""


def _ascii(value, minimum=1, maximum=8192):
    return (type(value) is str and minimum <= len(value) <= maximum
            and all(33 <= ord(c) <= 126 for c in value))


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError()
        result[key] = value
    return result


def _reject_constant(value):
    raise ValueError()


def _request(request, request_type, allowed_calendar_id):
    if type(request) is not request_type or request.method not in ('GET', 'POST'):
        raise ValueError()
    if (type(request.timeout_seconds) is not int or not 1 <= request.timeout_seconds <= 10
            or not _ascii(request.url, maximum=1500)):
        raise ValueError()
    parsed = urlsplit(request.url)
    if parsed.scheme != 'https' or parsed.netloc != _HOST or parsed.fragment:
        raise ValueError()
    if not parsed.path.startswith(_PREFIX):
        raise ValueError()
    pieces = parsed.path[len(_PREFIX):].split('/')
    if len(pieces) not in (2, 3) or pieces[1] != 'events':
        raise ValueError()
    calendar = unquote(pieces[0], errors='strict')
    if (calendar != allowed_calendar_id
            or not _ascii(calendar, maximum=250) or quote(calendar, safe='') != pieces[0]
            or calendar.lower() in ('primary', 'default', 'personal', 'principal')):
        raise ValueError()
    if request.method == 'GET':
        if len(pieces) != 3 or not _HEX.fullmatch(pieces[2]) or parsed.query or request.body is not None:
            raise ValueError()
    elif len(pieces) != 2 or parsed.query != 'sendUpdates=none':
        raise ValueError()
    headers = request.headers
    required = {'Authorization', 'Accept'} | ({'Content-Type'} if request.method == 'POST' else set())
    if (type(headers) is not dict or set(headers) != required
            or headers['Accept'] != 'application/json'
            or not isinstance(headers['Authorization'], str)
            or not headers['Authorization'].startswith('Bearer ')
            or not _ascii(headers['Authorization'][7:], minimum=20)):
        raise ValueError()
    body = None
    if request.method == 'POST':
        if headers['Content-Type'] != 'application/json':
            raise ValueError()
        event = request.body
        if (type(event) is not dict or set(event) != {'id', 'summary', 'status',
                'transparency', 'start', 'end', 'extendedProperties'}
                or type(event['id']) is not str or not _HEX.fullmatch(event['id'])
                or event['summary'] != 'NEXUS - TESTE FICTICIO'
                or event['status'] != 'confirmed' or event['transparency'] != 'opaque'):
            raise ValueError()
        times = []
        for key in ('start', 'end'):
            if type(event[key]) is not dict or set(event[key]) != {'dateTime'}:
                raise ValueError()
            raw = event[key]['dateTime']
            if type(raw) is not str or len(raw) > 40:
                raise ValueError()
            instant = datetime.fromisoformat(raw)
            if instant.tzinfo is None or instant.utcoffset() != timedelta(0):
                raise ValueError()
            if instant.astimezone(timezone.utc).isoformat() != raw:
                raise ValueError()
            times.append(instant)
        if not timedelta(0) < times[1] - times[0] <= timedelta(days=1):
            raise ValueError()
        properties = event['extendedProperties']
        if type(properties) is not dict or set(properties) != {'private'}:
            raise ValueError()
        private = properties['private']
        if (type(private) is not dict or set(private) != {'nexusOwner', 'nexusIntent'}
                or any(type(v) is not str or not _HEX.fullmatch(v) for v in private.values())):
            raise ValueError()
        body = json.dumps(event, separators=(',', ':'), ensure_ascii=True,
                          allow_nan=False).encode('ascii')
        if len(body) > 16384:
            raise ValueError()
    return parsed.path + ('?' + parsed.query if parsed.query else ''), dict(headers), body


class GoogleCalendarCreateTransport:
    def __init__(self, *, allowed_calendar_id, enabled=False):
        if (type(enabled) is not bool or not _ascii(allowed_calendar_id, maximum=250)
                or any(c in allowed_calendar_id for c in '/\\%')
                or allowed_calendar_id.lower() in ('.', '..', 'primary', 'default',
                                                     'personal', 'principal')):
            raise ValueError('Explicit transport gate required')
        self._enabled = enabled
        self._calendar_id = allowed_calendar_id

    def __call__(self, request):
        try:
            from .calendar_write_candidate import HttpRequest, HttpResponse
        except ImportError:
            raise CalendarTransportUnavailable('Calendar transport unavailable') from None
        if not self._enabled:
            return HttpResponse(0)
        connection = None
        try:
            path, headers, body = _request(request, HttpRequest, self._calendar_id)
            timeout = min(request.timeout_seconds, 5)
            # Secure client defaults without create_default_context's ambient
            # SSLKEYLOGFILE side effect. No custom CA/insecure context accepted.
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            context.load_default_certs()
            context.set_alpn_protocols(['http/1.1'])
            deadline = time.monotonic() + timeout
            connection = http.client.HTTPSConnection(_HOST, timeout=timeout, context=context)
            # Class-level HTTP debugging must never dump Authorization/body.
            connection.set_debuglevel(0)
            connection.connect()

            def remaining():
                left = deadline - time.monotonic()
                if left <= 0:
                    raise TimeoutError()
                if connection.sock is not None:
                    connection.sock.settimeout(left)
                return left

            remaining()
            # Exactly ONE request call. No retry, token refresh or redirect path.
            connection.request(request.method, path, body=body, headers=headers)
            remaining()
            response = connection.getresponse()
            remaining()
            status = response.status
            if type(status) is not int or not 100 <= status <= 599 or 300 <= status < 400:
                return HttpResponse(0)
            if status >= 400:
                # Candidate classifies 401/403/404/409/412/429/5xx. Error bodies
                # never need decoding, exposure or unbounded consumption.
                return HttpResponse(status)
            if (response.getheader('Content-Encoding', 'identity') != 'identity'
                    or response.getheader('Content-Type', '').split(';')[0].strip().lower()
                    != 'application/json'):
                return HttpResponse(0)
            length = response.getheader('Content-Length')
            if length is not None and (not length.isascii() or not length.isdigit()
                                       or int(length) > _MAX_BODY):
                return HttpResponse(0)
            payload = bytearray()
            while True:
                remaining()
                chunk = response.read1(min(16384, _MAX_BODY + 1 - len(payload)))
                remaining()
                if type(chunk) is not bytes:
                    return HttpResponse(0)
                payload.extend(chunk)
                if len(payload) > _MAX_BODY:
                    return HttpResponse(0)
                if not chunk:
                    break
            if length is not None and len(payload) != int(length):
                return HttpResponse(0)
            result = json.loads(payload.decode('utf-8'), object_pairs_hook=_unique,
                                parse_constant=_reject_constant)
            if type(result) is not dict:
                return HttpResponse(0)
            return HttpResponse(status, result)
        except Exception:
            # Includes timeout after POST: may already have applied. No retry.
            return HttpResponse(0)
        finally:
            if connection is not None:
                try:
                    connection.close()
                except Exception:
                    pass
