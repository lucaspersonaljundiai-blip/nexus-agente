"""Fail closed on empty/whitespace-only Render log types in both offline CLIs.

Entirely synthetic inputs; no network, credentials, provider calls or M0 claims.
"""
from __future__ import annotations

import contextlib
import io
import json
import unittest
from unittest.mock import patch

from render_request_evidence import main as exporter_main
from render_window_reconcile import main as reconciler_main

START = '2026-11-09T08:00:00Z'
END = '2026-11-09T08:10:00Z'
SECRET = 'SYNTHETIC_SECRET_MUST_NOT_APPEAR'


def run_cli(func, kind, is_reconciler=False):
    row = {
        'id': 'SYNTHETIC_PRIVATE_ID',
        'timestamp': '2026-11-09T08:01:00Z',
        'labels': [
            {'name': 'type', 'value': kind},
            {'name': 'method', 'value': 'POST'},
            {'name': 'statusCode', 'value': '200'},
            {'name': 'path', 'value': '/webhooks/whatsapp?token=' + SECRET},
        ],
        'message': SECRET,
    }
    output = io.StringIO()
    with patch('sys.stdin', io.StringIO(json.dumps({'hasMore': False, 'logs': [row]}))):
        with contextlib.redirect_stdout(output):
            code = func([START, END]) if is_reconciler else func()
    rendered = output.getvalue()
    return code, json.loads(rendered), rendered


class RenderEmptyLogTypeContract(unittest.TestCase):
    def check_both(self, kind, expected_code, expected_count=0):
        for name, func, is_reconciler in (
            ('exporter', exporter_main, False),
            ('reconciler', reconciler_main, True),
        ):
            with self.subTest(cli=name, type_label=repr(kind)):
                code, result, output = run_cli(func, kind, is_reconciler)
                self.assertEqual(code, expected_code)
                self.assertNotIn(SECRET, output)
                self.assertNotIn('SYNTHETIC_PRIVATE_ID', output)
                if expected_code == 2:
                    self.assertEqual(result, {'error': 'invalid_input', 'requests': []})
                else:
                    self.assertEqual(len(result['requests']), expected_count)
                    if is_reconciler:
                        self.assertFalse(result['m0_proven'])
                    if expected_count:
                        self.assertEqual(result['requests'][0]['path'], '/webhooks/whatsapp')

    def test_empty_and_whitespace_only_types_rejected(self):
        for label_value in ('', ' ', '\t', ' \t '):
            self.check_both(label_value, 2)

    def test_padded_types_rejected_in_both_clis(self):
        # Noncanonical request labels must never produce a false zero-request page.
        # Valid non-request/unknown labels without padding remain ignorable.
        for label_value in ('request ', ' request', '\trequest', 'app ', ' build',
                            'future-provider-type '):
            self.check_both(label_value, 2)

    def test_invisible_or_control_types_rejected_in_both_clis(self):
        # Unicode format controls and ASCII control characters may visually
        # impersonate `request` and must not silently become a zero-request page.
        for label_value in ('request\u200b', 'request\u200d', 'request\u2060',
                            'request\ufeff', 're\x00quest', 're\x1bquest'):
            self.check_both(label_value, 2)

    def test_known_nonrequest_types_remain_ignored(self):
        for label_value in ('app', 'build'):
            self.check_both(label_value, 0)

    def test_nonempty_other_type_remains_ignored(self):
        self.check_both('future-provider-type', 0)

    def test_valid_request_still_sanitized(self):
        self.check_both('request', 0, 1)


if __name__ == '__main__':
    unittest.main(verbosity=2)
