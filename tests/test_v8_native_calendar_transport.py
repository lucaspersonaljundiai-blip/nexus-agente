"""Local network boundary fixtures; never real Calendar or credentials."""
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
import unittest
from urllib.error import HTTPError
from urllib.parse import quote

from scripts.v8_native_calendar_transport import (
    NativeCalendarLock, V8GoogleChangeHTTPSClient, calendar_lock_key,
)
from nexus_integrado.nexus_adaptacao.calendar_write_candidate import (
    HttpRequest, TestCalendarGrant, WriteIntent,
)
from nexus_integrado.nexus_adaptacao.google_oauth_write_exchange import WRITE_SCOPES

NOW = datetime(2026, 11, 20, 20, tzinfo=timezone.utc)
TOKEN = 'fixture-token-' + 'x' * 40


class Response:
    def __init__(self, status=200, body=None):
        self.status = status
        self.raw = body if type(body) is bytes else json.dumps(body or {}).encode()
    def __enter__(self):
        return self
    def __exit__(self, *args):
        pass
    def read(self, maximum):
        return self.raw[:maximum]


class NativeTransportTests(unittest.TestCase):
    def setUp(self):
        self.now, self.allowed, self.calls = NOW, True, []
        self.grant = TestCalendarGrant('clinic-ci', 'calendar-ci@example.com',
            'professional-ci', 'unit-ci', NOW + timedelta(minutes=5), TOKEN,
            WRITE_SCOPES, True)
        self.intent = WriteIntent('clinic-ci', self.grant.calendar_id,
            'professional-ci', 'unit-ci', 'run-ci:booking-ci', 'change-ci',
            'reschedule', NOW + timedelta(hours=2), NOW + timedelta(hours=2, minutes=30), '"old"')
        self.response = Response(200, {'id': self.intent.event_id})
        self.on_request = None
    def opener(self, request, timeout):
        self.calls.append(request)
        if self.on_request:
            self.on_request()
        if isinstance(self.response, Exception):
            raise self.response
        return self.response
    def client(self, *, enabled=True):
        return V8GoogleChangeHTTPSClient(grant=self.grant, intent=self.intent,
            current_authority=lambda: self.allowed, clock=lambda: self.now,
            enabled=enabled, open_request=self.opener)
    def request(self, method='GET'):
        i = self.intent
        url = ('https://www.googleapis.com/calendar/v3/calendars/'
               + quote(i.calendar_id, safe='') + '/events/' + i.event_id)
        headers = {'Authorization': 'Bearer ' + TOKEN, 'Accept': 'application/json'}
        body = None
        if method != 'GET':
            url += '?sendUpdates=none'
            headers['If-Match'] = i.expected_etag
        if method == 'PATCH':
            headers['Content-Type'] = 'application/json'
            body = {'start': {'dateTime': i.start.isoformat()}, 'end': {'dateTime': i.end.isoformat()},
                    'extendedProperties': {'private': {'nexusOwner': i.owner, 'nexusIntent': i.fingerprint}}}
        return HttpRequest(method, url, headers, body)

    def test_disabled_or_revoked_capability_does_no_network(self):
        self.assertEqual(self.client(enabled=False)(self.request()).status, 0)
        self.allowed = False
        self.assertEqual(self.client()(self.request('PATCH')).status, 0)
        self.assertEqual(self.calls, [])

    def test_exact_get_and_patch_only_use_bound_event(self):
        client = self.client()
        self.assertEqual(client(self.request()).status, 200)
        self.assertEqual(client(self.request('PATCH')).status, 200)
        self.assertEqual([r.method for r in self.calls], ['GET', 'PATCH'])
        self.assertEqual(self.calls[-1].get_header('If-match'), '"old"')
        self.assertEqual(json.loads(self.calls[-1].data)['extendedProperties']['private']['nexusIntent'],
                         self.intent.fingerprint)

    def test_no_create_or_foreign_operation_endpoint(self):
        valid = self.request('PATCH')
        mutations = [replace(valid, method='POST'), replace(valid, method='DELETE'),
                     replace(valid, url=valid.url.replace('www.googleapis.com','example.com')),
                     replace(valid, url=valid.url.replace(self.intent.event_id, '0'*64)),
                     replace(valid, url=valid.url + '&extra=1')]
        for request in mutations:
            self.assertEqual(self.client()(request).status, 0)
        self.assertEqual(self.calls, [])

    def test_patch_requires_exact_version_and_intent_body(self):
        valid = self.request('PATCH')
        for bad in [replace(valid, headers=valid.headers | {'If-Match': '"other"'}),
                    replace(valid, headers=valid.headers | {'X-Extra': 'secret'}),
                    replace(valid, body=valid.body | {'summary': 'overwrite'}),
                    replace(valid, body=valid.body | {'extendedProperties': {'private': {'nexusIntent': 'a'*64}}})]:
            self.assertEqual(self.client()(bad).status, 0)
        self.assertEqual(self.calls, [])

    def test_cancel_only_accepts_one_empty_204_receipt(self):
        self.intent = replace(self.intent, operation='cancel')
        self.response = Response(204, b'')
        self.assertEqual(self.client()(self.request('DELETE')).status, 204)
        self.assertEqual([r.method for r in self.calls], ['DELETE'])
        self.response = Response(204, b'unexpected')
        self.assertEqual(self.client()(self.request('DELETE')).status, 0)

    def test_expiry_or_revocation_during_response_is_unknown(self):
        self.on_request = lambda: setattr(self, 'now', self.grant.expires_at)
        self.assertEqual(self.client()(self.request('PATCH')).status, 0)
        self.assertEqual(len(self.calls), 1)
        self.now = NOW
        self.on_request = lambda: setattr(self, 'allowed', False)
        self.assertEqual(self.client()(self.request()).status, 0)

    def test_precondition_failure_is_returned_without_retry(self):
        self.response = HTTPError(self.request().url, 412, 'private message', {}, None)
        self.assertEqual(self.client()(self.request('PATCH')).status, 412)
        self.assertEqual(len(self.calls), 1)

    def test_same_transport_does_not_repeat_a_mutation(self):
        client = self.client()
        self.assertEqual(client(self.request('PATCH')).status, 200)
        self.assertEqual(client(self.request('PATCH')).status, 0)
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(client(self.request()).status, 200)

    def test_missing_scope_cannot_bypass_candidate_via_transport(self):
        self.grant = replace(self.grant, scopes=())
        self.assertEqual(self.client()(self.request('PATCH')).status, 0)
        self.assertEqual(self.calls, [])

    def test_ambiguous_json_and_oversized_response_are_rejected(self):
        for raw in (b'{"id":"a","id":"b"}', b'{"number":NaN}', b'[]', b'x'*32769):
            self.response = Response(200, raw)
            self.assertEqual(self.client()(self.request()).status, 0)

    def test_grant_scope_mismatch_is_denied(self):
        self.grant = replace(self.grant, calendar_id='other@example.com')
        self.assertEqual(self.client()(self.request('PATCH')).status, 0)
        self.assertEqual(self.calls, [])

    def test_repr_contains_no_token_or_calendar(self):
        self.assertNotIn(TOKEN, repr(self.client()))
        self.assertNotIn(self.intent.calendar_id, repr(self.client()))


class LockTests(unittest.TestCase):
    def test_calendar_scope_excludes_other_bookings_same_resource(self):
        binding = dict(clinic_id='c',calendar_id='calendar',professional_id='p',unit_id='u')
        self.assertEqual(calendar_lock_key(binding | {'session_id':'a'}),
                         calendar_lock_key(binding | {'session_id':'b'}))
        self.assertEqual(calendar_lock_key(binding), calendar_lock_key(binding | {
            'clinic_id':'other-clinic','professional_id':'other-professional','unit_id':'other-unit'}))
        self.assertNotEqual(calendar_lock_key(binding), calendar_lock_key(binding | {'calendar_id':'other'}))

    def test_disabled_lock_never_opens_connection(self):
        lock = NativeCalendarLock(lambda: self.fail('No database expected'))
        with lock({}) as acquired:
            self.assertFalse(acquired)

    def test_acquired_lock_is_released_after_failure(self):
        class Connection:
            def __init__(self):
                self.sql, self.closed = [], False
            @contextmanager
            def cursor(self):
                yield self
            def execute(self, sql, params):
                self.sql.append((sql,params))
            def fetchone(self):
                return (True,)
            def rollback(self):
                pass
            def close(self):
                self.closed = True
        conn = Connection()
        lock = NativeCalendarLock(lambda: conn, enabled=True, authority=lambda: True)
        with self.assertRaises(RuntimeError):
            with lock(dict(clinic_id='c',calendar_id='calendar',professional_id='p',unit_id='u')) as acquired:
                self.assertTrue(acquired)
                raise RuntimeError('fixture')
        self.assertTrue(conn.closed)
        self.assertEqual(len(conn.sql), 2)
        self.assertEqual(conn.sql[0][1], conn.sql[1][1])
        self.assertIn('pg_advisory_unlock', conn.sql[1][0])


if __name__ == '__main__':
    unittest.main()
