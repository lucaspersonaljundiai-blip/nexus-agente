"""Offline-only QA for multi-page Render evidence envelopes.

These synthetic cases exercise the reconciler's pagination and cross-page
identity contracts, which cannot be exercised by the single-page parity
checks in test_render_dual_cli_consistency_20261110.py.
No network, database, credentials, patient data, or M0 attestation.
"""
from __future__ import annotations

import contextlib
import io
import json
import unittest
from unittest.mock import patch

import render_request_evidence as exporter
import render_window_reconcile as reconciler

START = '2026-11-10T17:00:00Z'
END = '2026-11-10T18:00:00Z'
SECRET = 'SYNTHETIC_QUERY_VALUE_DO_NOT_EXPORT'


def log_row(identity: str, stamp: str, *, status: str = '200',
            path: str = '/webhooks/whatsapp', kind: str = 'request') -> dict:
    return {
        'id': identity, 'timestamp': stamp, 'message': SECRET,
        'labels': [
            {'name': 'type', 'value': kind},
            {'name': 'method', 'value': 'POST'},
            {'name': 'statusCode', 'value': status},
            {'name': 'path', 'value': path},
            {'name': 'userAgent', 'value': SECRET},
        ],
    }


def run_cli(module, source: object) -> tuple[int, dict]:
    stdin = io.StringIO(json.dumps(source, ensure_ascii=True))
    stdout = io.StringIO()
    with patch('sys.stdin', stdin), contextlib.redirect_stdout(stdout):
        status = (module.main([START, END]) if module is reconciler
                  else module.main())
    return status, json.loads(stdout.getvalue())


class TestRenderMultiPageContract(unittest.TestCase):
    def assert_private(self, output: dict) -> None:
        serialized = json.dumps(output, sort_keys=True)
        self.assertNotIn(SECRET, serialized)
        self.assertNotIn('opaque-', serialized)
        self.assertFalse(output.get('m0_proven', False))

    def assert_invalid(self, source: object) -> None:
        status, output = run_cli(reconciler, source)
        self.assertEqual(status, 2)
        self.assertEqual(output, {'error': 'invalid_input', 'requests': []})
        self.assert_private(output)

    def test_cross_page_replay_and_window_boundaries(self) -> None:
        before = log_row('opaque-before', '2026-11-10T16:59:59.999999999Z')
        first = log_row('opaque-first', '2026-11-10T17:00:00Z',
                        path='/operator/calendar/read?code=' + SECRET)
        second = log_row('opaque-second', '2026-11-10T17:59:59.999999999Z')
        after = log_row('opaque-after', '2026-11-10T18:00:00Z')
        pages = [
            {'logs': [before, first], 'hasMore': True},
            {'logs': [first, second, after], 'hasMore': False},
        ]
        code, output = run_cli(reconciler, {'pages': pages})
        self.assertEqual(code, 0)
        self.assertEqual(output['unique_requests_in_window'], 2)
        self.assertEqual(output['excluded_out_of_window'], 2)
        self.assertEqual(output['duplicates_discarded'], 1)
        self.assertEqual(len(output['requests']), 2)
        self.assertEqual(output['requests'][0]['path'], '/operator/calendar/read')
        self.assertTrue(output['requests'][0]['query_present'])
        self.assertEqual(output['coverage'], 'not_attested_by_log_cursor')
        self.assertFalse(output['m0_proven'])
        self.assert_private(output)

    def test_equal_timestamp_spelling_is_order_independent_across_pages(self) -> None:
        first = log_row('opaque-same', '2026-11-10T17:05:10.1Z')
        second = log_row('opaque-same', '2026-11-10T17:05:10.100000000Z')
        def evaluate(left, right):
            return run_cli(reconciler, {'pages': [
                {'logs': [left], 'hasMore': True},
                {'logs': [right], 'hasMore': False},
            ]})
        a_code, a = evaluate(first, second)
        b_code, b = evaluate(second, first)
        self.assertEqual((a_code, b_code), (0, 0))
        self.assertEqual(a, b)
        self.assertEqual(a['unique_requests_in_window'], 1)
        self.assertEqual(a['duplicates_discarded'], 1)
        self.assert_private(a)

    def test_conflicting_identity_across_pages_fails_closed(self) -> None:
        first = log_row('opaque-conflict', '2026-11-10T17:10:00Z')
        changed = log_row('opaque-conflict', '2026-11-10T17:10:00Z', status='503')
        self.assert_invalid({'pages': [
            {'logs': [first], 'hasMore': True},
            {'logs': [changed], 'hasMore': False},
        ]})

    def test_pagination_must_end_and_follow_exact_order(self) -> None:
        for pages in (
            [{'logs': [], 'hasMore': True}],
            [{'logs': [], 'hasMore': False}, {'logs': [], 'hasMore': False}],
            [{'logs': [], 'hasMore': True}, {'logs': [], 'hasMore': True}],
            [{'logs': [], 'hasMore': True}, {'logs': []}],
            [{'logs': [], 'hasMore': 1}],
        ):
            with self.subTest(pages=pages):
                self.assert_invalid({'pages': pages})

    def test_mixed_outer_wrapper_and_upstream_error_are_rejected(self) -> None:
        for extra in ({'logs': []}, {'hasMore': False}, {'error': SECRET},
                      {'errors': [SECRET]}):
            with self.subTest(keys=list(extra)):
                self.assert_invalid({'pages': [
                    {'logs': [], 'hasMore': False}], **extra})

    def test_malformed_app_row_in_secondary_page_does_not_hide_errors(self) -> None:
        app = log_row('opaque-app', '2026-11-10T17:10:00Z', kind='app')
        app['labels'][0]['value'] = '   '
        self.assert_invalid({'pages': [
            {'logs': [], 'hasMore': True},
            {'logs': [app], 'hasMore': False},
        ]})

    def test_single_page_exporter_rejects_incomplete_multi_page_input(self) -> None:
        code, output = run_cli(exporter, {'logs': [], 'hasMore': True})
        self.assertEqual(code, 2)
        self.assertEqual(output, {'error': 'incomplete_page', 'requests': []})
        self.assert_private(output)


if __name__ == '__main__':
    unittest.main()
