"""Bounded HTTPS transport for V6 fictional Google Calendar CREATE/readback.

This does not obtain OAuth, permissions, patient data or a scheduling claim.
It only executes the exact HttpRequest created by CalendarWriteCandidate
after its trusted policy and prewrite/lease checks. No retries or redirects.
The caller MUST construct it with the already authorized test calendar and
the same in-memory bearer token as its scoped candidate. Disabled by default.
"""
import json
import re
from urllib.error import HTTPError
from urllib.parse import quote, urlsplit
from urllib.request import Request as URLRequest, build_opener

from nexus_integrado.nexus_adaptacao.calendar_write_candidate import (
    HttpRequest, HttpResponse,
)
from nexus_integrado.nexus_adaptacao.google_readonly import _NoGoogleRedirect

_EVENT_ID = re.compile(r"[A-Za-z0-9_-]{5,255}\Z")
_BEARER = re.compile(r"[!-~]{20,8192}\Z")
_MAX_RESPONSE = 131072


class V6GoogleHTTPSClient:
    def __init__(self, *, calendar_id, bearer_token, enabled=False,
                 open_request=None):
        if (type(calendar_id) is not str
                or not 1 <= len(calendar_id) <= 250
                or calendar_id.strip().lower() in (
                    "primary", "default", "principal", "personal")
                or any(ord(ch) < 33 or ord(ch) > 126 for ch in calendar_id)
                or type(bearer_token) is not str
                or _BEARER.fullmatch(bearer_token) is None
                or type(enabled) is not bool
                or (open_request is not None and not callable(open_request))):
            raise PermissionError("Authorized V6 test Google transport required")
        self._calendar_id = calendar_id
        self._token = bearer_token
        self._enabled = enabled
        self._open = open_request

    def __repr__(self):
        return "V6GoogleHTTPSClient(<redacted>, approved=False)"

    def _request(self, req):
        if self._enabled is not True or type(req) is not HttpRequest:
            return None
        if (type(req.url) is not str or type(req.headers) is not dict
                or type(req.timeout_seconds) is not int
                or not 1 <= req.timeout_seconds <= 20
                or req.method not in ("GET", "POST")):
            return None
        url = urlsplit(req.url)
        prefix = ("/calendar/v3/calendars/" +
                  quote(self._calendar_id, safe="") + "/events")
        if (url.scheme != "https" or url.netloc != "www.googleapis.com"
                or url.fragment or url.username or url.password or url.port
                or url.path != prefix and not url.path.startswith(prefix + "/")):
            return None
        if req.headers.get("Authorization") != "Bearer " + self._token:
            return None
        if req.headers.get("Accept") != "application/json":
            return None
        if req.method == "GET":
            suffix = url.path[len(prefix) + 1:]
            if (url.path == prefix or not _EVENT_ID.fullmatch(suffix)
                    or url.query or set(req.headers) != (
                        {"Authorization", "Accept"}) or req.body is not None):
                return None
            return URLRequest(req.url, headers=dict(req.headers), method="GET")
        if (url.path != prefix or url.query != "sendUpdates=none"
                or set(req.headers) != (
                    {"Authorization", "Accept", "Content-Type"})
                or req.headers.get("Content-Type") != "application/json"
                or type(req.body) is not dict):
            return None
        body = req.body
        if (set(body) != {"id", "summary", "status", "transparency",
                          "start", "end", "extendedProperties"}
                or type(body.get("id")) is not str
                or _EVENT_ID.fullmatch(body["id"]) is None
                or body.get("summary") != "NEXUS - TESTE FICTICIO"
                or body.get("status") != "confirmed"
                or body.get("transparency") != "opaque"
                or type(body.get("start")) is not dict
                or type(body.get("end")) is not dict
                or set(body["start"]) != {"dateTime"}
                or set(body["end"]) != {"dateTime"}
                or type(body["start"]["dateTime"]) is not str
                or type(body["end"]["dateTime"]) is not str
                or type(body.get("extendedProperties")) is not dict
                or set(body["extendedProperties"]) != {"private"}
                or type(body["extendedProperties"]["private"]) is not dict
                or set(body["extendedProperties"]["private"]) != (
                    {"nexusOwner", "nexusIntent"})
                or not all(type(v) is str and 1 <= len(v) <= 256
                           for v in body["extendedProperties"]["private"].values())):
            return None
        data = json.dumps(
            body, separators=(",", ":"), ensure_ascii=True).encode("ascii")
        if len(data) > 8192:
            return None
        return URLRequest(req.url, data=data, headers=dict(req.headers),
                          method="POST")

    def __call__(self, req):
        try:
            parsed = self._request(req)
            if parsed is None:
                return HttpResponse(0)
            opener = (self._open if self._open is not None
                      else build_opener(_NoGoogleRedirect()).open)
            with opener(parsed, timeout=req.timeout_seconds) as response:
                code = getattr(response, "status", None)
                if code not in (200, 201):
                    return HttpResponse(0)
                raw = response.read(_MAX_RESPONSE + 1)
                if type(raw) is not bytes or len(raw) > _MAX_RESPONSE:
                    return HttpResponse(0)
                data = json.loads(raw)
                return (HttpResponse(code, data) if type(data) is dict
                        else HttpResponse(0))
        except HTTPError as error:
            # Never echo provider responses, URLs, headers, tokens or text.
            return HttpResponse(error.code
                                if error.code in (
                                    400, 401, 403, 404, 409, 410,
                                    412, 422, 429) else 0)
        except Exception:
            return HttpResponse(0)
