"""Offline regression: reject non-standard JSON NaN/Infinity before evidence export.

A malformed Render JSON envelope must not be accepted as a valid zero-log
page merely because the non-finite token is in a currently ignored field.
Synthetic inputs only; this test performs no Render/network calls.
"""
from __future__ import annotations

import contextlib
import io
import json
import unittest
from unittest.mock import patch

from render_request_evidence import main as exporter_main
from render_window_reconcile import main as reconciler_main

START = '2026-11-08T12:00:00Z'
END = '2026-11-08T13:00:00Z'


def invoke(function, payload, is_reconciler=False):
    capture = io.StringIO()
    with patch('sys.stdin', io.StringIO(payload)), contextlib.redirect_stdout(capture):
        exit_code = function([START, END]) if is_reconciler else function()
    return exit_code, json.loads(capture.getvalue())


class NonFiniteJsonInput(unittest.TestCase):
    def assert_both(self, payload, expected_code):
        for name, function, is_reconciler in (
                ('exporter', exporter_main, False),
                ('reconciler', reconciler_main, True)):
            with self.subTest(tool=name, payload=payload):
                code, result = invoke(function, payload, is_reconciler)
                self.assertEqual(code, expected_code)
                if expected_code == 2:
                    self.assertEqual(result, {'error': 'invalid_input', 'requests': []})
                else:
                    self.assertEqual(result['requests'], [])

    def test_reject_nonfinite_tokens_in_ignored_envelope_fields(self):
        for token in ('NaN', 'Infinity', '-Infinity'):
            with self.subTest(token=token):
                self.assert_both(
                    '{"hasMore":false,"logs":[],"ignored":' + token + '}', 2)

    def test_reject_nonfinite_token_in_ignored_nonrequest_record(self):
        self.assert_both(
            '{"hasMore":false,"logs":[{"id":"SYNTHETIC","timestamp":'
            '"2026-11-08T12:05:00Z","labels":[{"name":"type","value":"app"}],'
            '"extra":NaN}]}', 2)

    def test_reconciler_rejects_nonfinite_outer_pages_metadata(self):
        code, result = invoke(
            reconciler_main,
            '{"pages":[{"logs":[],"hasMore":false}],"ignored":Infinity}', True)
        self.assertEqual(code, 2)
        self.assertEqual(result, {'error': 'invalid_input', 'requests': []})

    def test_valid_json_number_and_string_still_accepted(self):
        for value in ('1.25', '1e2', '"NaN"'):
            with self.subTest(value=value):
                self.assert_both(
                    '{"hasMore":false,"logs":[],"ignored":' + value + '}', 0)


    def test_reject_valid_json_numeric_exponent_overflow(self):
        # These are valid JSON numbers, unlike bare NaN/Infinity constants.
        # Python float parsing can silently overflow them to infinity.
        for token in ('1e9999', '-1e9999', '1E99999'):
            with self.subTest(token=token):
                self.assert_both(
                    '{"hasMore":false,"logs":[],"ignored":' + token + '}', 2)

    def test_accept_finite_json_numeric_extremes(self):
        for token in ('1e308', '-1e308', '1e-9999'):
            with self.subTest(token=token):
                self.assert_both(
                    '{"hasMore":false,"logs":[],"ignored":' + token + '}', 0)

if __name__ == '__main__':
    unittest.main(verbosity=2)
