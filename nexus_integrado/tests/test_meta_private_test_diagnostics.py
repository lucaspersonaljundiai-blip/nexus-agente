"""Offline exception/HTTP fixtures only; never repeat an operational attempt."""
import io
import json
import ssl
import unittest
import urllib.error
from types import SimpleNamespace
from unittest.mock import patch
from nexus_adaptacao import meta_test_reply_once as one
from test_meta_private_test_run import Database, NOW
from test_meta_test_reply_once import fake_config, CLINIC, SENDER

SENTINEL = 'SECRET-MUST-NOT-APPEAR-recipient-token-url-body'


class Response:
    status = 200
    def __init__(self, raw): self.raw = raw
    def __enter__(self): return self
    def __exit__(self, *_): return False
    def read(self, size):
        assert size == 4097
        return self.raw


class PrivateDiagnosticTests(unittest.TestCase):
    def execute(self, *, error=None, raw=None, result_unknown=False):
        env = fake_config()
        env['NEXUS_META_PRIVATE_TEST_RUN_ENABLED'] = '1'
        approval = one.PrivateTestReplyApproval('synthetic-diagnostic', 'synthetic-operator',
            CLINIC, SENDER, NOW-1, NOW+300)
        db = Database()
        db.result_commit_unknown = result_unknown
        opener = unittest.mock.Mock()
        if error is not None:
            opener.open.side_effect = error
        else:
            opener.open.return_value = Response(raw)
        with patch.dict('sys.modules', {'psycopg': SimpleNamespace(connect=db.connect)}), \
                patch.object(one.urllib.request, 'build_opener', return_value=opener):
            result = one.send_private_approved_test_reply(env, approval, clock=lambda: NOW)
        self.assertEqual(opener.open.call_count, 1)
        self.assertNotIn(SENTINEL, json.dumps(result))
        self.assertNotIn(SENDER, json.dumps(result))
        self.assertFalse(result['retry_allowed'])
        self.assertFalse(result['delivery_confirmed'])
        return result, db

    def test_http190_retains_only_numeric_codes_and_unknown(self):
        raw = json.dumps({'error': {'message': SENTINEL, 'type': SENTINEL,
            'code': 190, 'error_subcode': 463, 'fbtrace_id': SENTINEL}}).encode()
        error = urllib.error.HTTPError('https://'+SENTINEL, 400, SENTINEL, {}, io.BytesIO(raw))
        result, db = self.execute(error=error)
        self.assertEqual((result['failure_stage'], result['failure_class']), ('http', 'http_error'))
        self.assertEqual((result['http_status'], result['meta_code'], result['meta_subcode']), (400, 190, 463))
        self.assertFalse(result['provider_accepted'])
        self.assertTrue(result['result_persisted'])
        self.assertTrue(result['reconciliation_required'])
        self.assertEqual(next(iter(db.rows.values()))[2], 'unknown')

    def test_http_body_bounded_malformed_duplicate_and_nonnumeric_ignored(self):
        for raw in (b'x'*4097, b'{bad'+SENTINEL.encode(),
                b'{"error":{"code":190,"code":10}}',
                b'{"error":{"code":"190","error_subcode":true}}',
                b'{"error":{"code":-1,"error_subcode":2147483648}}'):
            with self.subTest(raw_kind=raw[:10]):
                result, _ = self.execute(error=urllib.error.HTTPError(
                    'https://'+SENTINEL, 403, SENTINEL, {}, io.BytesIO(raw)))
                self.assertEqual(result['http_status'], 403)
                self.assertIsNone(result['meta_code'])
                self.assertIsNone(result['meta_subcode'])

    def test_timeout_tls_and_connection_allowlist(self):
        for error, expected in ((TimeoutError(SENTINEL), 'timeout'),
                (urllib.error.URLError(TimeoutError(SENTINEL)), 'timeout'),
                (urllib.error.URLError(ssl.SSLError(SENTINEL)), 'tls_error'),
                (ConnectionResetError(SENTINEL), 'connection_error'),
                (urllib.error.URLError(SENTINEL), 'transport_error')):
            with self.subTest(expected=expected):
                result, _ = self.execute(error=error)
                self.assertEqual(result['failure_stage'], 'transport')
                self.assertEqual(result['failure_class'], expected)
                self.assertIsNone(result['http_status'])
                self.assertFalse(result['provider_accepted'])

    def test_invalid_success_response_distinguished_from_transport(self):
        for raw in (SENTINEL.encode(), b'{"messages":[]}',
                b'{"messages":[{"id":"not-a-wamid"}]}'):
            result, _ = self.execute(raw=raw)
            self.assertEqual((result['failure_stage'], result['failure_class']),
                ('response_parse', 'invalid_response'))
            self.assertFalse(result['provider_accepted'])
        result, _ = self.execute(raw=b'x'*4097)
        self.assertEqual(result['failure_class'], 'response_too_large')

    def test_success_has_no_failure_and_persistence_unknown_is_truthful(self):
        raw = b'{"messages":[{"id":"wamid.synthetic"}]}'
        result, _ = self.execute(raw=raw)
        self.assertTrue(result['provider_accepted'])
        self.assertIsNone(result['failure_stage'])
        self.assertIsNone(result['failure_class'])
        result, _ = self.execute(raw=raw, result_unknown=True)
        self.assertTrue(result['provider_accepted'])
        self.assertFalse(result['result_persisted'])
        self.assertEqual((result['failure_stage'], result['failure_class']),
            ('persistence', 'storage_error'))


if __name__ == '__main__': unittest.main()
