"""Offline transport/candidate integration. No real provider calls."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
from http.client import HTTPSConnection as RealHTTPSConnection
import ssl
import unittest
from unittest.mock import patch

from nexus_adaptacao.calendar_write_candidate import (
    CalendarWriteCandidate, HttpRequest, TestCalendarGrant, WriteIntent, WRITE_SCOPE,
)
from nexus_adaptacao.google_calendar_http_transport import (
    GoogleCalendarHttpTransport, CalendarTransportError, MAX_RESPONSE_BYTES,
)

MODULE = 'nexus_adaptacao.google_calendar_http_transport'


class WireResponse:
    def __init__(self, status, body=None, raw=None):
        self.status = status
        self.payload = raw if raw is not None else json.dumps(body).encode()
        self.limit = None
    def read(self, limit):
        self.limit = limit
        return self.payload[:limit]


class TransportTests(unittest.TestCase):
    def setUp(self):
        for name in ('socket.socket', 'socket.create_connection'):
            blocker = patch(name, side_effect=AssertionError('Network forbidden'))
            blocker.start()
            self.addCleanup(blocker.stop)
        self.now = datetime(2026, 10, 26, tzinfo=timezone.utc)
        self.grant = TestCalendarGrant('clinic', 'test@example.invalid', 'dentist', 'unit',
            self.now + timedelta(hours=1), 'fake-token-never-send-123', (WRITE_SCOPE,), True)
        self.intent = WriteIntent('clinic', self.grant.calendar_id, 'dentist', 'unit',
            'booking', 'operation', 'create', self.now + timedelta(days=1),
            self.now + timedelta(days=1, minutes=30))
        self.transport = GoogleCalendarHttpTransport(self.grant, enabled=True)
        self.candidate = CalendarWriteCandidate(self.grant, transport=self.transport,
            clock=lambda: self.now, prewrite_check=lambda i: True)
        self.replies = []
        self.calls = []
        self.connections = []
        case = self
        class Connection:
            def __init__(self, host, port, *, timeout, context):
                case.assertEqual((host, port), ('www.googleapis.com', 443))
                case.assertTrue(context.check_hostname)
                case.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
                case.assertLessEqual(timeout, 15)
                self.closed = False
                case.connections.append(self)
            def request(self, method, target, *, body, headers):
                case.calls.append((method, target, body, headers))
            def getresponse(self):
                value = case.replies.pop(0)
                if isinstance(value, Exception): raise value
                return value
            def close(self): self.closed = True
            def set_debuglevel(self, level): case.assertEqual(level, 0)
        mock = patch(MODULE + '.http.client.HTTPSConnection', side_effect=Connection)
        self.builder = mock.start()
        self.addCleanup(mock.stop)

    def event(self):
        i = self.intent
        return dict(id=i.event_id, etag='"v1"', status='confirmed',
            summary='NEXUS - TESTE FICTICIO', transparency='opaque',
            start={'dateTime': i.start.isoformat()}, end={'dateTime': i.end.isoformat()},
            extendedProperties={'private': {'nexusOwner': i.owner, 'nexusIntent': i.fingerprint}})

    def request(self):
        return HttpRequest('GET', self.candidate._url(self.intent),
            {'Authorization': 'Bearer ' + self.grant.token, 'Accept': 'application/json'})

    def test_creation_uses_candidate_and_one_write(self):
        response = WireResponse(201, self.event())
        self.replies = [WireResponse(404), response]
        self.assertEqual(self.candidate.attempt(self.intent).state, 'applied')
        self.assertEqual([c[0] for c in self.calls], ['GET', 'POST'])
        self.assertTrue(self.calls[1][1].endswith('?sendUpdates=none'))
        self.assertEqual(json.loads(self.calls[1][2])['id'], self.intent.event_id)
        self.assertEqual(response.limit, 3_000_001)
        self.assertTrue(all(c.closed for c in self.connections))

    def test_lost_write_response_reconciles_without_retry(self):
        self.replies = [WireResponse(404), TimeoutError('secret'), WireResponse(200, self.event())]
        outcome = self.candidate.attempt(self.intent)
        self.assertEqual((outcome.state, outcome.reason), ('applied', 'reconciled'))
        self.assertEqual([c[0] for c in self.calls], ['GET', 'POST', 'GET'])

    def test_uncertain_then_explicit_reconcile_is_get_only(self):
        self.replies = [WireResponse(404), TimeoutError(), WireResponse(404)]
        self.assertEqual(self.candidate.attempt(self.intent).state, 'unknown')
        self.replies = [WireResponse(200, self.event())]
        self.assertEqual(self.candidate.reconcile(self.intent).state, 'applied')
        self.assertEqual([c[0] for c in self.calls], ['GET', 'POST', 'GET', 'GET'])

    def test_disabled_by_default_and_disabled_grant(self):
        for transport in (GoogleCalendarHttpTransport(self.grant),
                          GoogleCalendarHttpTransport(replace(self.grant, enabled=False), enabled=True)):
            with self.assertRaises(CalendarTransportError): transport(self.request())
        self.builder.assert_not_called()

    def test_destination_rejected_before_connect(self):
        request = self.request()
        for url in ('http://www.googleapis.com/calendar/v3/calendars/x/events',
                    request.url.replace('www.googleapis.com', 'www.googleapis.com.evil.invalid'),
                    request.url.replace('https://', 'https://token@'),
                    request.url.replace('www.googleapis.com', 'www.googleapis.com:8443'),
                    request.url + '#fragment', request.url + '?other=1',
                    request.url.replace('test%40example.invalid', 'other%40example.invalid')):
            with self.subTest(url=url), self.assertRaises(CalendarTransportError):
                self.transport(replace(request, url=url))
        self.builder.assert_not_called()

    def test_redirects_never_followed(self):
        for status in (301, 302, 303, 307, 308):
            self.replies = [WireResponse(status, raw=b'secret redirect target')]
            before = len(self.calls)
            with self.assertRaises(CalendarTransportError) as caught: self.transport(self.request())
            self.assertEqual(len(self.calls), before + 1)
            self.assertNotIn('secret', str(caught.exception))

    def test_limits_and_malformed_response_fail_closed(self):
        for response in (WireResponse(206, {}), WireResponse(200, []),
                         WireResponse(200, raw=b'not json'),
                         WireResponse(200, raw=b'x' * (MAX_RESPONSE_BYTES + 1))):
            self.replies = [response]
            with self.assertRaises(CalendarTransportError): self.transport(self.request())

    def test_headers_timeout_and_body_rejected_before_connect(self):
        request = self.request()
        for bad in (replace(request, timeout_seconds=16), replace(request, timeout_seconds=0),
                    replace(request, timeout_seconds=True), replace(request, body={}),
                    replace(request, headers=request.headers | {'Host': 'evil.invalid'}),
                    replace(request, headers=request.headers | {'Authorization': 'Bearer wrong'})):
            with self.assertRaises(CalendarTransportError): self.transport(bad)
        self.builder.assert_not_called()

    def test_provider_error_body_not_exposed_or_read(self):
        response = WireResponse(401, raw=b'secret')
        self.replies = [response]
        result = self.transport(self.request())
        self.assertEqual(result.status, 401)
        self.assertIsNone(result.body)
        self.assertIsNone(response.limit)

    def test_network_failure_sanitized_without_retry(self):
        self.replies = [OSError('secret token')]
        with self.assertRaises(CalendarTransportError) as caught: self.transport(self.request())
        self.assertNotIn('secret', str(caught.exception))
        self.assertEqual(len(self.calls), 1)
        self.assertTrue(self.connections[0].closed)

    def test_inherited_http_debug_is_disabled_before_request(self):
        # Real stdlib connection, but no request/socket can run. Global debug
        # otherwise makes http.client print the Authorization header on send.
        with patch('http.client.HTTPConnection.debuglevel', 1):
            with patch(MODULE + '.http.client.HTTPSConnection', RealHTTPSConnection):
                connection = RealHTTPSConnection('www.googleapis.com')
            self.assertEqual(connection.debuglevel, 1)
            self.builder.side_effect = lambda *a, **k: connection
            def request(*args, **kwargs):
                self.assertEqual(connection.debuglevel, 0)
            with patch.object(connection, 'request', side_effect=request), \
                 patch.object(connection, 'getresponse', return_value=WireResponse(404)):
                self.assertEqual(self.transport(self.request()).status, 404)


if __name__ == '__main__': unittest.main()
