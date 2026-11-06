"""Fail closed on absent HTTP paths in offline NEXUS request evidence.

All fixtures are synthetic. This optional QA suite does not exercise Meta,
Google, PostgreSQL or an operational patient journey.
"""
import contextlib
import io
import json
import unittest
from unittest.mock import patch

from render_request_evidence import main as exporter_main, safe_request_row
from render_window_reconcile import _request, main as reconciler_main, reconcile


START = '2026-11-06T01:59:00Z'
STAMP = '2026-11-06T02:00:00Z'
END = '2026-11-06T02:01:00Z'


def request(path=None, include_path=True):
    labels = [
        {'name': 'type', 'value': 'request'},
        {'name': 'method', 'value': 'POST'},
        {'name': 'statusCode', 'value': '200'},
    ]
    if include_path:
        labels.append({'name': 'path', 'value': path})
    return {'id': 'synthetic-request-id', 'timestamp': STAMP,
            'labels': labels, 'message': 'SYNTHETIC_SECRET'}


def invoke_exporter(entry):
    out = io.StringIO()
    with patch('sys.stdin', io.StringIO(json.dumps({'hasMore': False, 'logs': [entry]}))), contextlib.redirect_stdout(out):
        status = exporter_main()
    return status, json.loads(out.getvalue()), out.getvalue()


def invoke_reconciler(entry):
    out = io.StringIO()
    with patch('sys.stdin', io.StringIO(json.dumps({'hasMore': False, 'logs': [entry]}))), contextlib.redirect_stdout(out):
        status = reconciler_main([START, END])
    return status, json.loads(out.getvalue()), out.getvalue()


class MissingHttpPathTests(unittest.TestCase):
    def test_exporter_direct_rejects_missing_and_empty_paths(self):
        for entry in (request(include_path=False), request('')):
            with self.subTest(labels=entry['labels']):
                self.assertIsNone(safe_request_row(entry))

    def test_exporter_cli_rejects_missing_and_empty_paths_without_leak(self):
        for entry in (request(include_path=False), request('')):
            with self.subTest(labels=entry['labels']):
                status, result, raw = invoke_exporter(entry)
                self.assertEqual((status, result), (2, {'error': 'invalid_input', 'requests': []}))
                self.assertNotIn('SYNTHETIC_SECRET', raw)

    def test_reconciler_direct_rejects_missing_and_empty_paths(self):
        for entry in (request(include_path=False), request('')):
            with self.subTest(labels=entry['labels']):
                with self.assertRaisesRegex(ValueError, 'missing_request_path'):
                    _request(entry)
                with self.assertRaisesRegex(ValueError, 'missing_request_path'):
                    reconcile([{'hasMore': False, 'logs': [entry]}], START, END)

    def test_reconciler_cli_rejects_missing_and_empty_paths_without_leak(self):
        for entry in (request(include_path=False), request('')):
            with self.subTest(labels=entry['labels']):
                status, result, raw = invoke_reconciler(entry)
                self.assertEqual((status, result), (2, {'error': 'invalid_input', 'requests': []}))
                self.assertNotIn('SYNTHETIC_SECRET', raw)

    def test_nonempty_unknown_route_remains_counted_but_redacted(self):
        entry = request('/private/synthetic-patient?token=SYNTHETIC_SECRET')
        exported = safe_request_row(entry)
        self.assertIsNotNone(exported)
        self.assertEqual(exported['path'], '[redacted-path]')
        result = reconcile([{'hasMore': False, 'logs': [entry]}], START, END)
        self.assertEqual(result['unique_requests_in_window'], 1)
        self.assertEqual(result['requests'][0]['path'], '[redacted-path]')
        self.assertNotIn('SYNTHETIC_SECRET', json.dumps(result))

    def test_valid_known_route_remains_counted(self):
        entry = request('/webhooks/whatsapp?token=SYNTHETIC_SECRET')
        self.assertEqual(safe_request_row(entry)['path'], '/webhooks/whatsapp')
        result = reconcile([{'hasMore': False, 'logs': [entry]}], START, END)
        self.assertEqual(result['unique_requests_in_window'], 1)
        self.assertEqual(result['requests'][0]['path'], '/webhooks/whatsapp')


if __name__ == '__main__':
    unittest.main()
