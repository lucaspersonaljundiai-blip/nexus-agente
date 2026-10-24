"""No HTTP: exact PR64 fixture plus fake HTTPSConnection, sockets forbidden."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import socket
import ssl
import sys
import unittest
from unittest.mock import Mock, patch

from nexus_adaptacao import google_calendar_write_transport as transport

CALENDAR = 'synthetic@group.calendar.google.com'
BASE = 'https://www.googleapis.com/calendar/v3/calendars/synthetic%40group.calendar.google.com/events'
TOKEN = 'SYNTHETIC-TOKEN-' + 'x' * 30


class FakeResponse:
    def __init__(self, status=200, body=b'{}', headers=None):
        self.status, self.body = status, body
        self.headers = {'Content-Type': 'application/json'} if headers is None else headers
        self.reads = []

    def getheader(self, name, default=None):
        return self.headers.get(name, default)

    def read1(self, size):
        self.reads.append(size)
        part, self.body = self.body[:size], self.body[size:]
        return part


class TransportGateTests(unittest.TestCase):
    def test_reject_unsafe_host_calendar_bindings(self):
        for calendar in ('primary', '..', 'x/y', 'x%2Fy', 'x\\y', '', 'x\ny'):
            with self.subTest(calendar=calendar), self.assertRaises(ValueError):
                transport.GoogleCalendarCreateTransport(allowed_calendar_id=calendar)

    def test_missing_dependency_sanitized(self):
        with patch.dict(sys.modules, {'nexus_adaptacao.calendar_write_candidate': None}):
            with self.assertRaises(transport.CalendarTransportUnavailable) as raised:
                transport.GoogleCalendarCreateTransport(allowed_calendar_id=CALENDAR)(None)
            self.assertEqual(str(raised.exception), 'Calendar transport unavailable')
            self.assertIsNone(raised.exception.__cause__)


@unittest.skipUnless(os.environ.get('NEXUS_CREATE_DEPENDENCY_FIXTURE'),
                     'Explicit byte-pinned PR64 source fixture required')
class TransportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.name = 'nexus_adaptacao.calendar_write_candidate'
        cls.previous = sys.modules.get(cls.name)
        path = Path(os.environ['NEXUS_CREATE_DEPENDENCY_FIXTURE']) / 'nexus_adaptacao/calendar_write_candidate.py'
        raw = path.read_bytes()
        blob = hashlib.sha1(b'blob ' + str(len(raw)).encode() + b'\0' + raw).hexdigest()
        if blob != 'b8aada1366ac8c8455ebba80a1aad531a7d770cc':
            raise AssertionError('PR64 dependency source mismatch')
        spec = importlib.util.spec_from_file_location(cls.name, path)
        cls.w = importlib.util.module_from_spec(spec)
        sys.modules[cls.name] = cls.w
        spec.loader.exec_module(cls.w)

    @classmethod
    def tearDownClass(cls):
        if cls.previous is None:
            sys.modules.pop(cls.name, None)
        else:
            sys.modules[cls.name] = cls.previous

    def setUp(self):
        self.no_network = patch.object(socket, 'socket', side_effect=AssertionError('Network forbidden'))
        self.no_network.start()
        self.addCleanup(self.no_network.stop)
        self.conn = Mock()
        self.response = FakeResponse()
        self.conn.getresponse.return_value = self.response
        self.factory_patch = patch.object(transport.http.client, 'HTTPSConnection', return_value=self.conn)
        self.factory = self.factory_patch.start()
        self.addCleanup(self.factory_patch.stop)
        self.time_patch = patch.object(transport.time, 'monotonic', return_value=100.0)
        self.monotonic = self.time_patch.start()
        self.addCleanup(self.time_patch.stop)
        self.client = transport.GoogleCalendarCreateTransport(allowed_calendar_id=CALENDAR, enabled=True)
        self.get = self.w.HttpRequest('GET', BASE + '/' + 'a' * 64,
            {'Authorization': 'Bearer ' + TOKEN, 'Accept': 'application/json'})
        self.body = {'id': 'a' * 64, 'summary': 'NEXUS - TESTE FICTICIO',
            'status': 'confirmed', 'transparency': 'opaque',
            'start': {'dateTime': '2026-10-24T14:00:00+00:00'},
            'end': {'dateTime': '2026-10-24T14:30:00+00:00'},
            'extendedProperties': {'private': {'nexusOwner': 'b' * 64, 'nexusIntent': 'c' * 64}}}
        self.post = self.w.HttpRequest('POST', BASE + '?sendUpdates=none',
            dict(self.get.headers, **{'Content-Type': 'application/json'}), self.body)

    def test_default_off_no_connection(self):
        result = transport.GoogleCalendarCreateTransport(allowed_calendar_id=CALENDAR)(self.post)
        self.assertEqual(result.status, 0)
        self.factory.assert_not_called()

    def test_valid_get_fixed_host_tls_timeout_and_close(self):
        self.assertEqual(self.client(self.get).status, 200)
        self.factory.assert_called_once()
        args, kwargs = self.factory.call_args
        self.assertEqual(args, ('www.googleapis.com',))
        self.assertEqual(kwargs['timeout'], 5)
        self.assertEqual(kwargs['context'].verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(kwargs['context'].check_hostname)
        self.assertIsNone(kwargs['context'].keylog_filename)
        self.conn.request.assert_called_once_with('GET',
            '/calendar/v3/calendars/synthetic%40group.calendar.google.com/events/' + 'a' * 64,
            body=None, headers=self.get.headers)
        self.conn.close.assert_called_once()

    def test_valid_post_exact_fixture_body_no_retry(self):
        self.response.status = 201
        self.assertEqual(self.client(self.post).status, 201)
        self.assertEqual(self.conn.request.call_count, 1)
        sent = self.conn.request.call_args.kwargs
        self.assertEqual(json.loads(sent['body']), self.body)
        self.assertNotIn(TOKEN, repr(self.post))

    def test_wrong_type_and_request_subclass_denied(self):
        class Other(self.w.HttpRequest):
            pass
        for request in (object(), Other('GET', self.get.url, self.get.headers)):
            self.assertEqual(self.client(request).status, 0)
        self.factory.assert_not_called()

    def test_ssrf_aliases_other_calendar_noncanonical_path_and_queries_denied(self):
        urls = ('http://' + self.get.url[8:], self.get.url.replace('www.googleapis.com', 'evil.invalid'),
            self.get.url.replace('www.googleapis.com', 'www.googleapis.com.evil.invalid'),
            self.get.url.replace('www.googleapis.com', 'user@www.googleapis.com'),
            self.get.url.replace('www.googleapis.com', 'www.googleapis.com:443'),
            self.get.url.replace('synthetic%40group.calendar.google.com', 'other%40example.invalid'),
            self.get.url.replace('synthetic%40group.calendar.google.com', 'primary'),
            self.get.url.replace('synthetic%40group.calendar.google.com', '%2e%2e%2Fevents'),
            self.get.url.replace('%40', '%2540'), self.get.url + '?x=1',
            self.get.url + '#fragment', self.get.url + '\n', self.get.url.replace('/events/', '/events//'))
        for url in urls:
            with self.subTest(url=url):
                self.assertEqual(self.client(replace(self.get, url=url)).status, 0)
        self.factory.assert_not_called()

    def test_patch_delete_and_post_notifications_denied(self):
        for request in (replace(self.post, method='PATCH'), replace(self.get, method='DELETE'),
                        replace(self.post, url=BASE + '?sendUpdates=all'),
                        replace(self.post, url=BASE + '?sendUpdates=none&sendUpdates=all')):
            self.assertEqual(self.client(request).status, 0)
        self.factory.assert_not_called()

    def test_header_injection_extra_headers_missing_bearer_denied(self):
        for headers in ({}, dict(self.get.headers, Authorization='Bearer token\r\nX: y'),
                        dict(self.get.headers, Authorization='Basic ' + TOKEN),
                        dict(self.get.headers, Host='evil.invalid'),
                        dict(self.get.headers, Cookie='secret'),
                        dict(self.get.headers, Accept='text/html')):
            self.assertEqual(self.client(replace(self.get, headers=headers)).status, 0)
        self.factory.assert_not_called()

    def test_unexpected_patient_content_or_invite_or_interval_denied(self):
        for body in (dict(self.body, summary='patient name'), dict(self.body, attendees=[]),
                     dict(self.body, description='secret'), dict(self.body, id='random'),
                     dict(self.body, start={'dateTime': '2026-10-24T14:00:00'}),
                     dict(self.body, end={'dateTime': '2026-10-24T13:00:00+00:00'})):
            self.assertEqual(self.client(replace(self.post, body=body)).status, 0)
        self.factory.assert_not_called()

    def test_redirect_unknown_without_follow_or_body_read(self):
        for status in (301, 302, 303, 307, 308):
            self.response.status = status
            self.assertEqual(self.client(self.post).status, 0)
        self.assertEqual(self.conn.request.call_count, 5)
        self.assertFalse(self.response.reads)

    def test_http_error_status_preserved_without_exposing_body(self):
        self.response.body = b'secret-error-body'
        for status in (400, 401, 403, 404, 409, 410, 412, 422, 429, 500, 503):
            self.response.status = status
            result = self.client(self.get)
            self.assertEqual(result.status, status)
            self.assertIsNone(result.body)
        self.assertFalse(self.response.reads)

    def test_post_timeout_is_unknown_and_not_retried(self):
        self.conn.getresponse.side_effect = TimeoutError(TOKEN)
        result = self.client(self.post)
        self.assertEqual(result.status, 0)
        self.assertNotIn(TOKEN, repr(result))
        self.conn.request.assert_called_once()
        self.conn.close.assert_called_once()

    def test_connect_failure_never_sends_or_retries(self):
        self.conn.connect.side_effect = OSError(TOKEN)
        self.assertEqual(self.client(self.post).status, 0)
        self.conn.request.assert_not_called()
        self.factory.assert_called_once()
        self.conn.close.assert_called_once()

    def test_declared_and_streamed_oversize_denied(self):
        for response in (FakeResponse(headers={'Content-Type': 'application/json',
                'Content-Length': str(transport._MAX_BODY + 1)}),
                FakeResponse(body=b'x' * (transport._MAX_BODY + 1))):
            self.conn.getresponse.return_value = response
            self.assertEqual(self.client(self.get).status, 0)
            self.assertTrue(all(size <= 16384 for size in response.reads))

    def test_malformed_json_duplicate_keys_nonfinite_and_nonobject_unknown(self):
        for body in (b'not json', b'[]', b'{"id":1,"id":2}', b'{"x":NaN}', b'\xff'):
            self.conn.getresponse.return_value = FakeResponse(body=body)
            self.assertEqual(self.client(self.get).status, 0)

    def test_wrong_content_encoding_type_or_incomplete_body_unknown(self):
        for headers in ({'Content-Type': 'text/html'},
                        {'Content-Type': 'application/json', 'Content-Encoding': 'gzip'},
                        {'Content-Type': 'application/json', 'Content-Length': '3'},
                        {'Content-Type': 'application/json', 'Content-Length': '-1'}):
            self.conn.getresponse.return_value = FakeResponse(headers=headers)
            self.assertEqual(self.client(self.get).status, 0)

    def test_expired_monotonic_budget_prevents_post(self):
        self.monotonic.side_effect = [100.0, 106.0]
        self.assertEqual(self.client(self.post).status, 0)
        self.conn.request.assert_not_called()

    def test_body_read_time_budget_unknown_no_retry(self):
        original = self.response.read1
        def slow(size):
            self.monotonic.return_value = 106.0
            return original(size)
        self.response.read1 = slow
        self.assertEqual(self.client(self.post).status, 0)
        self.conn.request.assert_called_once()

    def test_utf8_bom_is_unknown(self):
        self.response.body = b'\xef\xbb\xbf{}'
        self.assertEqual(self.client(self.get).status, 0)

    def test_ambient_ssl_key_logging_is_not_enabled_or_created(self):
        import tempfile
        with tempfile.TemporaryDirectory() as directory:
            keylog = Path(directory) / 'must-not-be-created.log'
            with patch.dict(os.environ, {'SSLKEYLOGFILE': str(keylog)}):
                self.assertEqual(self.client(self.get).status, 200)
            context = self.factory.call_args.kwargs['context']
            self.assertIsNone(context.keylog_filename)
            self.assertFalse(keylog.exists())

    def test_real_candidate_composes_get_post_and_returns_applied(self):
        now = datetime(2026, 10, 24, 12, tzinfo=timezone.utc)
        intent = self.w.WriteIntent('clinic', CALENDAR, 'pro', 'unit', 'booking', 'operation',
                                   'create', now + timedelta(hours=2), now + timedelta(hours=2, minutes=30))
        grant = self.w.TestCalendarGrant('clinic', CALENDAR, 'pro', 'unit', now + timedelta(hours=1),
                                        TOKEN, (self.w.WRITE_SCOPE,), True)
        def response():
            method = self.conn.request.call_args.args[0]
            if method == 'GET':
                return FakeResponse(status=404)
            event = json.loads(self.conn.request.call_args.kwargs['body'])
            event['etag'] = '"v1"'
            return FakeResponse(status=201, body=json.dumps(event).encode())
        self.conn.getresponse.side_effect = response
        candidate = self.w.CalendarWriteCandidate(grant, transport=self.client,
            clock=lambda: now, prewrite_check=lambda _: True)
        result = candidate.attempt(intent)
        self.assertEqual(result.state, 'applied')
        self.assertEqual([c.args[0] for c in self.conn.request.call_args_list], ['GET', 'POST'])
