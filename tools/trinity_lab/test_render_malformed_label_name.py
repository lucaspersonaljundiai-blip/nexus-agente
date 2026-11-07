"""Trinity QA: fail closed on malformed Render label names (synthetic only).

No network, credentials, real request logs, provider calls or E2E claims.
"""
import contextlib
import io
import json
import unittest
from unittest.mock import patch

from render_request_evidence import main as exporter_main, safe_request_row
from render_window_reconcile import _request, main as reconciler_main, reconcile

START = '2026-11-07T08:00:00Z'
END = '2026-11-07T08:10:00Z'


def row(name='customUnknown'):
    labels = [
        {'name': 'type', 'value': 'request'},
        {'name': 'method', 'value': 'GET'},
        {'name': 'statusCode', 'value': '200'},
        {'name': 'path', 'value': '/healthz?code=SYNTHETIC_SECRET'},
        {'name': name, 'value': 'SYNTHETIC_PRIVATE'},
    ]
    return {'id': 'SYNTHETIC_PRIVATE_ID', 'timestamp': '2026-11-07T08:01:00Z',
            'labels': labels, 'message': 'SYNTHETIC_PRIVATE_MESSAGE'}


def invoke(func, entry, args=None):
    output = io.StringIO()
    payload = json.dumps({'hasMore': False, 'logs': [entry]})
    with patch('sys.stdin', io.StringIO(payload)), contextlib.redirect_stdout(output):
        code = func() if args is None else func(args)
    return code, json.loads(output.getvalue()), output.getvalue()


class MalformedLabelName(unittest.TestCase):
    def test_exporter_direct_rejects_malformed_name(self):
        for name in (None, 7, True, [], {}, ['path'], {'name': 'path'}):
            with self.subTest(name_type=type(name).__name__):
                self.assertIsNone(safe_request_row(row(name)))

    def test_exporter_cli_rejects_without_leaks(self):
        for name in (None, 7, True, [], {}, ['path'], {'name': 'path'}):
            with self.subTest(name_type=type(name).__name__):
                code, result, output = invoke(exporter_main, row(name))
                self.assertEqual((code, result), (2, {'requests': [], 'error': 'invalid_input'}))
                self.assertNotIn('SYNTHETIC_PRIVATE', output)
                self.assertNotIn('SYNTHETIC_SECRET', output)

    def test_reconciler_direct_raises_valueerror_not_typeerror(self):
        for name in (None, 7, True, [], {}, ['path'], {'name': 'path'}):
            with self.subTest(name_type=type(name).__name__):
                with self.assertRaisesRegex(ValueError, 'invalid_log_label_name'):
                    _request(row(name))
                with self.assertRaisesRegex(ValueError, 'invalid_log_label_name'):
                    reconcile([{'hasMore': False, 'logs': [row(name)]}], START, END)

    def test_reconciler_cli_rejects_without_leaks(self):
        for name in (None, 7, True, [], {}, ['path'], {'name': 'path'}):
            with self.subTest(name_type=type(name).__name__):
                code, result, output = invoke(reconciler_main, row(name), [START, END])
                self.assertEqual((code, result), (2, {'requests': [], 'error': 'invalid_input'}))
                self.assertNotIn('SYNTHETIC_PRIVATE', output)
                self.assertNotIn('SYNTHETIC_SECRET', output)

    def test_unknown_string_name_still_allowed_and_redacted(self):
        entry = row('customUnknown')
        exp = safe_request_row(entry)
        self.assertEqual(exp['path'], '/healthz')
        self.assertNotIn('SYNTHETIC_SECRET', repr(exp))
        rec = reconcile([{'hasMore': False, 'logs': [entry]}], START, END)
        self.assertEqual(rec['unique_requests_in_window'], 1)
        self.assertEqual(rec['requests'][0]['path'], '/healthz')
        self.assertIs(rec['m0_proven'], False)
        self.assertNotIn('SYNTHETIC_PRIVATE', repr(rec))


if __name__ == '__main__':
    unittest.main(verbosity=2)
