"""Synthetic offline QA for duplicate Render log IDs (no network, no E2E).

A single-page exporter must not claim contradictory rows are valid evidence
after stripping the private ID and query. Exact repeats count only once.
"""
from __future__ import annotations

import contextlib
import io
import json
import unittest
from unittest.mock import patch

from render_request_evidence import main as exporter_main
from render_window_reconcile import main as reconciler_main

START, END = '2026-11-07T12:00:00Z', '2026-11-07T12:20:00Z'
PRIVATE_ID = 'SYNTHETIC_PRIVATE_LOG_ID'
PRIVATE_QUERY = 'SYNTHETIC_PRIVATE_QUERY'


def request(identity=PRIVATE_ID, stamp='2026-11-07T12:04:05.1Z',
            path='/webhooks/whatsapp?token=' + PRIVATE_QUERY, status='503'):
    return {'id': identity, 'timestamp': stamp,
            'message': 'patient=' + PRIVATE_QUERY,
            'labels': [{'name': 'type', 'value': 'request'},
                       {'name': 'method', 'value': 'POST'},
                       {'name': 'path', 'value': path},
                       {'name': 'statusCode', 'value': status}]}


def invoke(rows, reconciler=False):
    stdout = io.StringIO()
    payload = json.dumps({'hasMore': False, 'logs': rows})
    with patch('sys.stdin', io.StringIO(payload)), contextlib.redirect_stdout(stdout):
        code = (reconciler_main([START, END]) if reconciler
                else exporter_main())
    raw = stdout.getvalue()
    assert PRIVATE_ID not in raw and PRIVATE_QUERY not in raw, 'private data leaked'
    return code, json.loads(raw)


class RequestIdCollisionContract(unittest.TestCase):
    def test_exact_replay_is_counted_once(self):
        entry = request()
        for reconcile in (False, True):
            with self.subTest(reconciler=reconcile):
                code, payload = invoke([entry, dict(entry)], reconciler=reconcile)
                self.assertEqual(code, 0)
                self.assertEqual(len(payload['requests']), 1)
                if reconcile:
                    self.assertEqual(payload['duplicates_discarded'], 1)
                    self.assertIs(payload['m0_proven'], False)

    def test_equivalent_fractional_utc_replay_is_counted_once(self):
        for reconcile in (False, True):
            with self.subTest(reconciler=reconcile):
                code, payload = invoke([
                    request(stamp='2026-11-07T12:04:05.1Z'),
                    request(stamp='2026-11-07T12:04:05.100000000Z'),
                ], reconciler=reconcile)
                self.assertEqual(code, 0)
                self.assertEqual(len(payload['requests']), 1)

    def test_same_id_different_private_path_rejected(self):
        for reconcile in (False, True):
            with self.subTest(reconciler=reconcile):
                code, payload = invoke([
                    request(path='/patients/' + PRIVATE_QUERY + '/a'),
                    request(path='/patients/' + PRIVATE_QUERY + '/b'),
                ], reconciler=reconcile)
                self.assertEqual(code, 2)
                self.assertEqual(payload, {'error': 'invalid_input', 'requests': []})

    def test_same_id_different_private_query_rejected(self):
        for reconcile in (False, True):
            with self.subTest(reconciler=reconcile):
                code, payload = invoke([
                    request(path='/webhooks/whatsapp?token=' + PRIVATE_QUERY),
                    request(path='/webhooks/whatsapp?token=' + PRIVATE_QUERY + 'X'),
                ], reconciler=reconcile)
                self.assertEqual(code, 2)
                self.assertEqual(payload, {'error': 'invalid_input', 'requests': []})

    def test_same_id_conflicting_status_rejected(self):
        for reconcile in (False, True):
            with self.subTest(reconciler=reconcile):
                code, payload = invoke([request(status='200'), request(status='503')],
                                       reconciler=reconcile)
                self.assertEqual(code, 2)
                self.assertEqual(payload, {'error': 'invalid_input', 'requests': []})

    def test_distinct_ids_with_same_sanitized_path_remain_distinct(self):
        for reconcile in (False, True):
            with self.subTest(reconciler=reconcile):
                code, payload = invoke([
                    request(identity='SYNTHETIC_PRIVATE_LOG_ID_A',
                            path='/patients/' + PRIVATE_QUERY + '/a'),
                    request(identity='SYNTHETIC_PRIVATE_LOG_ID_B',
                            path='/patients/' + PRIVATE_QUERY + '/b'),
                ], reconciler=reconcile)
                self.assertEqual(code, 0)
                self.assertEqual(len(payload['requests']), 2)
                self.assertEqual([row['path'] for row in payload['requests']],
                                 ['[redacted-path]', '[redacted-path]'])


    def test_equivalent_fractional_utc_replay_is_order_invariant_for_both_clis(self):
        # A single Render request ID in two equivalent UTC spellings must
        # give identical sanitized JSON after deduplication in either order.
        a = request(stamp='2026-11-07T12:04:05.1Z')
        b = request(stamp='2026-11-07T12:04:05.100000000Z')
        for reconcile in (False, True):
            with self.subTest(reconciler=reconcile):
                first = invoke([a, b], reconciler=reconcile)
                second = invoke([b, a], reconciler=reconcile)
                self.assertEqual(first, second)
                self.assertEqual(first[0], 0)
                self.assertEqual(len(first[1]['requests']), 1)
                self.assertNotIn(PRIVATE_ID, json.dumps(first[1]))
                self.assertNotIn(PRIVATE_QUERY, json.dumps(first[1]))


    def test_distinct_ids_page_order_does_not_change_sanitized_json(self):
        # Separate request identities need deterministic evidence even when
        # Render returns the same complete page in the reverse order.
        # Exact UTC nanoseconds matter: whole seconds precede .1 seconds,
        # while .1Z and .100000000Z are the same instant.
        rows = [
            request(identity='SYNTHETIC_PRIVATE_ZERO',
                    stamp='2026-11-07T12:04:05Z',
                    path='/healthz', status='200'),
            request(identity='SYNTHETIC_PRIVATE_LATE',
                    stamp='2026-11-07T12:04:05.100000000Z',
                    path='/webhooks/whatsapp?token=' + PRIVATE_QUERY,
                    status='503'),
            request(identity='SYNTHETIC_PRIVATE_TIE',
                    stamp='2026-11-07T12:04:05.1Z',
                    path='/healthz', status='200'),
        ]
        for reconcile in (False, True):
            with self.subTest(reconciler=reconcile):
                first = invoke(rows, reconciler=reconcile)
                reversed_page = invoke(list(reversed(rows)), reconciler=reconcile)
                self.assertEqual(first, reversed_page)
                self.assertEqual(first[0], 0)
                self.assertEqual([r['path'] for r in first[1]['requests']],
                                 ['/healthz', '/healthz', '/webhooks/whatsapp'])
                self.assertNotIn(PRIVATE_QUERY, json.dumps(first))
                self.assertNotIn('SYNTHETIC_PRIVATE_', json.dumps(first))


if __name__ == '__main__':
    unittest.main(verbosity=2)
