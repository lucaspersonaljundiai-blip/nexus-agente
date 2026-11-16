"""Offline network-contract tests for V6 Google HTTPS adapter.

Every HTTP request uses an injected fake opener; no real tokens, OAuth,
patient records, network calls or Render credentials.
"""
import io
import json
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from urllib.error import HTTPError

from scripts.v6_google_https_transport import V6GoogleHTTPSClient
from nexus_integrado.nexus_adaptacao.calendar_write_candidate import (
    CalendarWriteCandidate, TestCalendarGrant, WriteIntent, HttpRequest,
)
from nexus_integrado.nexus_adaptacao.google_oauth_write_exchange import WRITE_SCOPES


class FakeResponse:
    def __init__(self, status, body):
        self.status = status
        self._stream = io.BytesIO(
            json.dumps(body).encode("utf-8") if type(body) is dict else body)
    def read(self, n=-1):
        return self._stream.read(n)
    def __enter__(self):
        return self
    def __exit__(self, *_):
        return False


class V6GoogleHTTPTransportTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 11, 16, 12, tzinfo=timezone.utc)
        self.calendar = "v6-ci@example.com"
        self.token = "ci-token-" + "q" * 80
        self.intent = WriteIntent(
            "ci-clinic", self.calendar, "ci-professional", "ci-unit",
            "nia-v6-test:operation-ci", "operation-ci", "create",
            self.now + timedelta(hours=3),
            self.now + timedelta(hours=3, minutes=30))
        self.called = []

    def transport(self, opener, *, enabled=True):
        return V6GoogleHTTPSClient(
            calendar_id=self.calendar, bearer_token=self.token,
            open_request=opener, enabled=enabled)

    def test_exact_google_get_404_and_single_post_with_readback(self):
        intent = self.intent

        def opener(request, *, timeout):
            self.called.append((
                request.get_method(), request.full_url, timeout,
                request.get_header("Authorization")))
            if request.get_method() == "GET":
                raise HTTPError(request.full_url, 404, "Not found", {}, None)
            body = json.loads(request.data)
            self.assertEqual(body["id"], intent.event_id)
            self.assertEqual(body["summary"], "NEXUS - TESTE FICTICIO")
            self.assertNotIn("attendees", body)
            result = {**body, "etag": '"v1"'}
            return FakeResponse(201, result)

        candidate = CalendarWriteCandidate(
            TestCalendarGrant(
                "ci-clinic", self.calendar, "ci-professional", "ci-unit",
                self.now + timedelta(minutes=30), self.token,
                WRITE_SCOPES, enabled=True),
            transport=self.transport(opener),
            clock=lambda: self.now,
            prewrite_check=lambda i: i == intent)
        result = candidate.attempt(intent)
        self.assertEqual(result.state, "applied")
        self.assertEqual(
            [x[0] for x in self.called], ["GET", "POST"])
        self.assertTrue(all(x[3] == "Bearer " + self.token
                            for x in self.called))
        self.assertIn("sendUpdates=none", self.called[1][1])

    def test_disabled_never_calls_network(self):
        def reject(*_, **__):
            raise AssertionError("no provider network permitted")
        client = self.transport(reject, enabled=False)
        path = "https://www.googleapis.com/calendar/v3/calendars/v6-ci%40example.com/events/operation-ci"
        r = client(HttpRequest(
            "GET", path,
            {"Authorization": "Bearer " + self.token,
             "Accept": "application/json"}))
        self.assertEqual(r.status, 0)
        self.assertNotIn(self.token, repr(client))

    def test_wrong_host_method_query_and_calendar_never_transmitted(self):
        paths = (
            "https://evil.example/calendar/v3/calendars/v6-ci%40example.com/events/event-123",
            "http://www.googleapis.com/calendar/v3/calendars/v6-ci%40example.com/events/event-123",
            "https://www.googleapis.com/calendar/v3/calendars/other%40example.com/events/event-123",
            "https://www.googleapis.com/calendar/v3/calendars/v6-ci%40example.com/events/event-123?sendUpdates=all",
            "https://www.googleapis.com/calendar/v3/calendars/v6-ci%40example.com/events/event-123#fragment",
        )
        def reject(*_, **__):
            raise AssertionError("bad URL must not reach transport")
        client = self.transport(reject)
        for path in paths:
            response = client(HttpRequest(
                "GET", path,
                {"Authorization": "Bearer " + self.token,
                 "Accept": "application/json"}))
            self.assertEqual(response.status, 0, path)
        self.assertEqual(client(HttpRequest(
            "DELETE", paths[0],
            {"Authorization": "Bearer " + self.token,
             "Accept": "application/json"})).status, 0)

    def test_wrong_bearer_is_denied(self):
        client = self.transport(lambda *args, **kwargs: self.fail("network"))
        uri = ("https://www.googleapis.com/calendar/v3/calendars/"
               "v6-ci%40example.com/events/event-123")
        response = client(HttpRequest("GET", uri, {
            "Authorization": "Bearer " + "wrong"*20,
            "Accept": "application/json"}))
        self.assertEqual(response.status, 0)

    def test_untrusted_body_refuses_patient_text_and_attendees(self):
        client = self.transport(lambda *args, **kwargs: self.fail("network"))
        uri = ("https://www.googleapis.com/calendar/v3/calendars/"
               "v6-ci%40example.com/events?sendUpdates=none")
        body = {
            "id": "event-123", "summary": "Patient confidential name",
            "status": "confirmed", "transparency": "opaque",
            "start": {"dateTime": self.now.isoformat()},
            "end": {"dateTime": (self.now+timedelta(minutes=30)).isoformat()},
            "extendedProperties": {"private": {
                "nexusOwner": "opaque", "nexusIntent": "opaque"}},
        }
        headers = {"Authorization": "Bearer " + self.token,
                   "Accept": "application/json",
                   "Content-Type": "application/json"}
        self.assertEqual(
            client(HttpRequest("POST", uri, headers, body)).status, 0)
        body["summary"] = "NEXUS - TESTE FICTICIO"
        body["attendees"] = [{"email": "patient@example.com"}]
        self.assertEqual(
            client(HttpRequest("POST", uri, headers, body)).status, 0)

    def test_google_redirect_and_giant_response_fail_closed(self):
        uri = ("https://www.googleapis.com/calendar/v3/calendars/"
               "v6-ci%40example.com/events/event-123")
        headers = {"Authorization": "Bearer " + self.token,
                   "Accept": "application/json"}
        def redirect(req, *, timeout):
            raise HTTPError(req.full_url, 302, "Redirect",
                            {"Location": "https://evil.example"}, None)
        self.assertEqual(self.transport(redirect)(
            HttpRequest("GET", uri, headers)).status, 0)
        self.assertEqual(self.transport(
            lambda req, **kwargs: FakeResponse(200, b"x"*131073))(
                HttpRequest("GET", uri, headers)).status, 0)
        self.assertEqual(self.transport(
            lambda req, **kwargs: FakeResponse(200, b"invalid json"))(
                HttpRequest("GET", uri, headers)).status, 0)

    def test_no_retry_after_provider_error(self):
        uri = ("https://www.googleapis.com/calendar/v3/calendars/"
               "v6-ci%40example.com/events/event-123")
        headers = {"Authorization": "Bearer " + self.token,
                   "Accept": "application/json"}
        count = []
        def failed(req, **kwargs):
            count.append(req)
            raise OSError("simulated secret info")
        response = self.transport(failed)(HttpRequest("GET", uri, headers))
        self.assertEqual(response.status, 0)
        self.assertEqual(len(count), 1)
        self.assertNotIn("secret", repr(response).lower())


if __name__ == "__main__":
    unittest.main()
