"""Offline Trinity QA: consistency and privacy across the two Render evidence CLIs.

Tests use only synthetic rows. They neither contact Render nor attest M0. The
exporter and window reconciler should agree on requests for a complete, single
page that lies entirely within the declared UTC window.
"""
from __future__ import annotations

import contextlib
import io
import json
import random
import unittest
from unittest.mock import patch

import render_request_evidence as exporter
import render_window_reconcile as reconciler

START = '2026-11-10T17:00:00Z'
END = '2026-11-10T18:00:00Z'
SECRET = 'SYNTHETIC_PRIVATE_NEVER_EXPORT'


def request_row(identity: str, *, kind: str = 'request', method: str = 'POST',
                path: str = '/webhooks/whatsapp', status: str = '200',
                timestamp: str = '2026-11-10T17:05:10.1Z') -> dict:
    return {
        'id': identity,
        'timestamp': timestamp,
        'message': SECRET,
        'labels': [
            {'name': 'type', 'value': kind},
            {'name': 'method', 'value': method},
            {'name': 'path', 'value': path},
            {'name': 'statusCode', 'value': status},
            {'name': 'userAgent', 'value': SECRET},
        ],
    }


def evaluate(module, source: object) -> tuple[int, dict]:
    """Exercise the actual CLI main functions, including their JSON parser."""
    stdin = io.StringIO(json.dumps(source, ensure_ascii=True))
    stdout = io.StringIO()
    with patch('sys.stdin', stdin), contextlib.redirect_stdout(stdout):
        if module is reconciler:
            result = module.main([START, END])
        else:
            result = module.main()
    return result, json.loads(stdout.getvalue())


class TestDualRenderCliConsistency(unittest.TestCase):
    def assert_same_requests(self, rows: list[dict]) -> None:
        envelope = {'logs': rows, 'hasMore': False}
        export_code, exported = evaluate(exporter, envelope)
        recon_code, reconciled = evaluate(reconciler, envelope)
        self.assertEqual(export_code, 0)
        self.assertEqual(recon_code, 0)
        self.assertEqual(exported['requests'], reconciled['requests'])
        self.assertFalse(reconciled['m0_proven'])
        self.assertEqual(reconciled['coverage'], 'not_attested_by_log_cursor')
        for output in (exported, reconciled):
            self.assertNotIn(SECRET, json.dumps(output))
            self.assertNotIn('SYNTHETIC_PRIVATE', json.dumps(output))

    def test_deterministic_mixed_pages_cross_cli_256_cases(self) -> None:
        paths = [
            '/', '/healthz', '/webhooks/whatsapp',
            '/operator/calendar/read?code=' + SECRET,
            '/operator/login/callback?state=' + SECRET,
            '/oauth/google/callback?code=' + SECRET,
            '/unlisted/sensitive/' + SECRET,
            '/operator/pilot/supervisor/start',
            '/operator/login\n?state=' + SECRET,
        ]
        randomizer = random.Random(202611101700)
        for index in range(256):
            with self.subTest(index=index):
                rows = []
                for offset in range(randomizer.randrange(0, 6)):
                    kind = randomizer.choice(['request', 'request', 'app', 'build'])
                    rows.append(request_row(f'opaque-{index}-{offset}', kind=kind,
                        path=randomizer.choice(paths),
                        method=randomizer.choice(['GET', 'POST', 'DELETE', 'OPTIONS']),
                        status=randomizer.choice(['200', '400', '403', '503']),
                        timestamp=randomizer.choice([
                            '2026-11-10T17:00:00.000000001Z',
                            '2026-11-10T17:05:10.1Z',
                            '2026-11-10T17:05:10.100000000Z',
                            '2026-11-10T17:59:59.999999999Z',
                        ])))
                self.assert_same_requests(rows)

    def test_malformed_type_and_critical_metadata_fail_closed(self) -> None:
        for name, modified in (
            ('blank type', lambda r: r['labels'][0].update(value='')),
            ('spaces type', lambda r: r['labels'][0].update(value='  ')),
            ('padded type', lambda r: r['labels'][0].update(value='request ')),
            ('nonprintable type', lambda r: r['labels'][0].update(value='request\x00')),
            ('wrong status', lambda r: r['labels'][3].update(value='700')),
            ('duplicate type', lambda r: r['labels'].append({'name': 'type', 'value': 'app'})),
            ('nonstr label name', lambda r: r['labels'][0].update(name=[])),
            ('missing path', lambda r: r['labels'].pop(2)),
            ('wrong timestamp', lambda r: r.update(timestamp='2026-11-31T17:05:10Z')),
            ('missing identity', lambda r: r.pop('id')),
        ):
            with self.subTest(case=name):
                row = request_row('opaque-test')
                modified(row)
                for module in (exporter, reconciler):
                    status, output = evaluate(module, {'hasMore': False, 'logs': [row]})
                    self.assertEqual(status, 2)
                    self.assertEqual(output, {'error': 'invalid_input', 'requests': []})

    def test_incomplete_and_error_envelopes_cannot_claim_empty(self) -> None:
        for envelope in (
            {'logs': [], 'hasMore': True},
            {'logs': []},
            {'logs': [], 'hasMore': False, 'error': SECRET},
            {'logs': [], 'hasMore': False, 'pages': []},
            {'hasMore': False},
            [],
        ):
            with self.subTest(envelope_type=str(type(envelope)), keys=str(envelope)[:50]):
                for module in (exporter, reconciler):
                    status, output = evaluate(module, envelope)
                    self.assertEqual(status, 2)
                    self.assertEqual(output['requests'], [])
                    self.assertIn('error', output)
                    self.assertNotIn(SECRET, json.dumps(output))

    def test_identical_replays_are_deterministic_and_private(self) -> None:
        first = request_row('opaque-equal', timestamp='2026-11-10T17:05:10.1Z',
                            path='/operator/calendar/read?code=' + SECRET)
        second = request_row('opaque-equal', timestamp='2026-11-10T17:05:10.100000000Z',
                             path='/operator/calendar/read?code=' + SECRET)
        for module in (exporter, reconciler):
            a_status, a = evaluate(module, {'logs': [first, second], 'hasMore': False})
            b_status, b = evaluate(module, {'logs': [second, first], 'hasMore': False})
            self.assertEqual((a_status, b_status), (0, 0))
            self.assertEqual(a['requests'], b['requests'])
            self.assertEqual(len(a['requests']), 1)
            self.assertEqual(a['requests'][0]['path'], '/operator/calendar/read')
            self.assertEqual(a['requests'][0]['query_present'], True)
            self.assertNotIn(SECRET, json.dumps(a))
            self.assertNotIn(SECRET, json.dumps(b))


if __name__ == '__main__':
    unittest.main()
