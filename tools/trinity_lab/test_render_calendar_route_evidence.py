"""Offline-only route evidence tests; all paths and identifiers are synthetic."""
import json
import unittest

from render_window_reconcile import reconcile

START = '2026-11-03T15:00:00Z'
END = '2026-11-03T16:00:00Z'


def request(path, identity='synthetic-1', status='403'):
    return {
        'id': identity, 'timestamp': '2026-11-03T15:07:15Z',
        'labels': [
            {'name': 'type', 'value': 'request'},
            {'name': 'method', 'value': 'GET'},
            {'name': 'statusCode', 'value': status},
            {'name': 'path', 'value': path},
        ],
        'message': 'SYNTHETIC_CONFIDENTIAL_MESSAGE',
    }


def reconcile_one(path, status='403'):
    return reconcile([{'hasMore': False, 'logs': [request(path, status=status)]}], START, END)


class CalendarRouteEvidenceTests(unittest.TestCase):
    def test_exact_calendar_read_path_preserved_without_query(self):
        result = reconcile_one('/operator/calendar/read?code=SYNTHETIC_SECRET')
        self.assertEqual(result['requests'][0]['path'], '/operator/calendar/read')
        self.assertNotIn('SYNTHETIC_SECRET', json.dumps(result))

    def test_read_landing_query_presence_without_query_disclosure(self):
        for path, present in (
            ('/operator/calendar/read', False),
            ('/operator/calendar/read?utm_source=SYNTHETIC_TRACKING', True),
            ('/operator/calendar/read?code=SYNTHETIC_SECRET', True),
        ):
            with self.subTest(present=present):
                result = reconcile_one(path, '400')
                row = result['requests'][0]
                self.assertEqual(row['path'], '/operator/calendar/read')
                self.assertIs(row['query_present'], present)
                self.assertEqual(row['status'], 400)
                self.assertFalse(result['m0_proven'])
                self.assertNotIn('SYNTHETIC_', json.dumps(result))
                self.assertNotIn('utm_source', json.dumps(result))
        # Other routes, particularly callbacks, must not expose this flag.
        callback = reconcile_one('/oauth/google/callback?code=SYNTHETIC_SECRET')
        self.assertNotIn('query_present', callback['requests'][0])

    def test_exact_calendar_check_path_preserved_without_query(self):
        result = reconcile_one('/operator/calendar/read/check?state=SYNTHETIC_SECRET', '503')
        self.assertEqual(result['requests'][0]['path'], '/operator/calendar/read/check')
        self.assertEqual(result['requests'][0]['status'], 503)
        self.assertNotIn('SYNTHETIC_SECRET', json.dumps(result))

    def test_read_script_and_write_route_milestones_match_exporter(self):
        # Four exact static paths are already permitted by render_request_evidence.
        for path in ('/operator/calendar/read/script',
                     '/operator/calendar/write/session',
                     '/operator/calendar/write/start',
                     '/operator/calendar/write/callback'):
            with self.subTest(path=path):
                result = reconcile_one(path + '?code=SYNTHETIC_SECRET&state=SYNTHETIC_SECRET')
                self.assertEqual(result['requests'][0]['path'], path)
                self.assertFalse(result['m0_proven'])
                self.assertEqual(result['coverage'], 'not_attested_by_log_cursor')
                self.assertNotIn('SYNTHETIC_SECRET', json.dumps(result))
        for path in ('/operator/calendar/write/callback/SYNTHETIC_PRIVATE',
                     '/operator/calendar/read/scriptExtra'):
            with self.subTest(lookalike=path):
                result = reconcile_one(path)
                self.assertEqual(result['requests'][0]['path'], '[redacted-path]')
                self.assertNotIn('SYNTHETIC_PRIVATE', json.dumps(result))

    def test_nested_or_prefix_paths_still_redacted(self):
        for path in ('/operator/calendar/read/check/private-patient',
                     '/operator/calendar/readExtra',
                     '/operator/calendar/read/checkExtra'):
            with self.subTest(path=path):
                self.assertEqual(reconcile_one(path)['requests'][0]['path'], '[redacted-path]')

    def test_http_success_not_m0_proof(self):
        result = reconcile_one('/operator/calendar/read/check?token=SYNTHETIC_SECRET', '200')
        self.assertFalse(result['m0_proven'])
        self.assertEqual(result['coverage'], 'not_attested_by_log_cursor')
        self.assertNotIn('SYNTHETIC_SECRET', json.dumps(result))
        self.assertNotIn('SYNTHETIC_CONFIDENTIAL_MESSAGE', json.dumps(result))


if __name__ == '__main__':
    unittest.main()
