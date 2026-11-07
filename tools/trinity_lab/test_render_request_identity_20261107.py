"""Synthetic-only QA: reject uncorrelatable Render request logs, never reveal secrets.

This tests offline exporter/reconciler contracts, NOT live Render or NEXUS M0.
"""
from __future__ import annotations

import contextlib
import io
import json
import unittest
from unittest.mock import patch

from render_request_evidence import main as exporter_main, safe_request_row
from render_window_reconcile import main as reconciler_main

START, END = '2026-11-07T11:00:00Z', '2026-11-07T11:20:00Z'
SECRET = 'SYNTHETIC_PRIVATE_DO_NOT_EXPORT'


def request():
    return {
        'id': SECRET,
        'timestamp': '2026-11-07T11:04:05.123456789Z',
        'message': 'patient=' + SECRET,
        'labels': [
            {'name': 'type', 'value': 'request'},
            {'name': 'method', 'value': 'POST'},
            {'name': 'statusCode', 'value': '503'},
            {'name': 'path', 'value': '/webhooks/whatsapp?code=' + SECRET},
        ],
    }


def run_cli(entry, reconcile=False):
    stream = io.StringIO()
    envelope = {'hasMore': False, 'logs': [entry]}
    with patch('sys.stdin', io.StringIO(json.dumps(envelope))), contextlib.redirect_stdout(stream):
        code = reconciler_main([START, END]) if reconcile else exporter_main()
    return code, json.loads(stream.getvalue()), stream.getvalue()


class RequestIdentityContractTests(unittest.TestCase):
    def assert_rejected_both(self, entry):
        for reconciler in (False, True):
            with self.subTest(reconciler=reconciler):
                code, parsed, raw = run_cli(entry, reconciler=reconciler)
                self.assertEqual(code, 2)
                self.assertEqual(parsed, {'error': 'invalid_input', 'requests': []})
                self.assertNotIn(SECRET, raw)

    def test_missing_empty_or_nontext_id_fails_closed(self):
        for identity in (None, '', 0, False, [], {}):
            with self.subTest(identity=repr(identity)):
                row = request()
                if identity is None:
                    row.pop('id')
                else:
                    row['id'] = identity
                self.assert_rejected_both(row)

    def test_missing_nontext_or_noncanonical_timestamp_fails_closed(self):
        for stamp in (None, '', 0, False, [],
                      '2026-11-07T11:04:05+00:00',
                      '2026-11-07T11:04:05.1234567890Z',
                      '2026-11-07T11:04Z'):
            with self.subTest(stamp=repr(stamp)):
                row = request()
                if stamp is None:
                    row.pop('timestamp')
                else:
                    row['timestamp'] = stamp
                self.assert_rejected_both(row)

    def test_impossible_utc_timestamp_fails_closed(self):
        for stamp in ('2026-02-30T11:04:05Z',
                      '2026-11-07T29:04:05Z',
                      '0000-11-07T11:04:05Z'):
            with self.subTest(stamp=stamp):
                row = request()
                row['timestamp'] = stamp
                self.assert_rejected_both(row)

    def test_valid_nanosecond_request_remains_sanitized(self):
        for reconciler in (False, True):
            with self.subTest(reconciler=reconciler):
                code, parsed, raw = run_cli(request(), reconcile=reconciler)
                self.assertEqual(code, 0)
                self.assertEqual(len(parsed['requests']), 1)
                self.assertEqual(parsed['requests'][0]['path'], '/webhooks/whatsapp')
                self.assertEqual(parsed['requests'][0]['status'], 503)
                self.assertEqual(parsed['requests'][0]['timestamp_utc'],
                                 '2026-11-07T11:04:05.123456789Z')
                self.assertNotIn(SECRET, raw)
                if reconciler:
                    self.assertIs(parsed['m0_proven'], False)

    def test_app_logs_remain_ignored_without_request_identity(self):
        row = request()
        row['labels'][0]['value'] = 'app'
        row.pop('id')
        row.pop('timestamp')
        for reconciler in (False, True):
            code, parsed, raw = run_cli(row, reconcile=reconciler)
            self.assertEqual(code, 0)
            self.assertEqual(parsed['requests'], [])
            self.assertNotIn(SECRET, raw)

    def test_direct_sanitization_stays_best_effort(self):
        # This API, unlike the CLI evidence contract, intentionally omits a
        # malformed timestamp instead of exposing it.
        row = request()
        row['timestamp'] = '2026-02-30T11:04:05Z'
        sanitized = safe_request_row(row)
        self.assertEqual(sanitized['path'], '/webhooks/whatsapp')
        self.assertNotIn('timestamp_utc', sanitized)
        self.assertNotIn(SECRET, repr(sanitized))


if __name__ == '__main__':
    unittest.main(verbosity=2)
