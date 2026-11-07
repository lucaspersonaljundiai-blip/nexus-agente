"""Synthetic-only contract: Render request/app log labels agree across Trinity exporters."""
import contextlib
import io
import json
import unittest
from unittest.mock import patch

from render_request_evidence import main as exporter_main
from render_window_reconcile import main as reconciler_main

START = '2026-11-07T08:00:00Z'
END = '2026-11-07T08:10:00Z'


def make_row(kind, invalid):
    labels = [{'name': 'type', 'value': kind}]
    if kind == 'request':
        labels += [
            {'name': 'method', 'value': 'GET'},
            {'name': 'statusCode', 'value': '200'},
            {'name': 'path', 'value': '/healthz?token=SYNTHETIC_SECRET'},
        ]
    labels += [{'name': ['SYNTHETIC_HIDDEN'] if invalid else 'customUnknown',
                'value': 'SYNTHETIC_PRIVATE'}]
    return {'id': 'SYNTHETIC_LOG_ID', 'timestamp': '2026-11-07T08:01:00Z',
            'labels': labels, 'message': 'SYNTHETIC_MESSAGE'}


def run_cli(main, row, is_reconciler=False):
    out = io.StringIO()
    payload = json.dumps({'hasMore': False, 'logs': [row]})
    with patch('sys.stdin', io.StringIO(payload)), contextlib.redirect_stdout(out):
        exit_code = main([START, END]) if is_reconciler else main()
    return exit_code, json.loads(out.getvalue()), out.getvalue()


class LabelTypeContract(unittest.TestCase):
    def assert_no_secrets(self, output):
        for marker in ('SYNTHETIC_SECRET', 'SYNTHETIC_PRIVATE',
                       'SYNTHETIC_HIDDEN', 'SYNTHETIC_MESSAGE', 'SYNTHETIC_LOG_ID'):
            self.assertNotIn(marker, output)

    def check_both(self, kind, invalid):
        row = make_row(kind, invalid)
        for is_reconciler, func in ((False, exporter_main), (True, reconciler_main)):
            with self.subTest(kind=kind, invalid=invalid, reconciler=is_reconciler):
                code, result, output = run_cli(func, row, is_reconciler)
                self.assert_no_secrets(output)
                if invalid:
                    self.assertEqual(code, 2)
                    self.assertEqual(result, {'requests': [], 'error': 'invalid_input'})
                else:
                    self.assertEqual(code, 0)
                    requests = result['requests']
                    self.assertEqual(len(requests), 1 if kind == 'request' else 0)
                    if kind == 'request':
                        self.assertEqual(requests[0]['path'], '/healthz')
                        self.assertEqual(requests[0]['status'], 200)
                    if is_reconciler:
                        self.assertIs(result['m0_proven'], False)

    def test_valid_request(self):
        self.check_both('request', False)

    def test_invalid_request(self):
        self.check_both('request', True)

    def test_valid_app_ignored_without_false_m0(self):
        self.check_both('app', False)

    def test_invalid_app_fails_closed(self):
        self.check_both('app', True)


if __name__ == '__main__':
    unittest.main(verbosity=2)
