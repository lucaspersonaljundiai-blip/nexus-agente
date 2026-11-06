"""Synthetic evidence QA for static first-operator routes; never expose OAuth query values.

This suite exercises optional OFFLINE helpers only, not a real authorization or M0.
"""
import json
import unittest

from render_request_evidence import safe_request_row
from render_window_reconcile import reconcile


ROUTES = (
    '/operator/enroll',
    '/operator/enroll/script',
    '/operator/enroll/identify-start',
    '/operator/enroll/login-start',
    '/operator/enroll/reset',
    '/operator/identify',
    '/operator/identify/start',
    '/operator/identify/callback',
    '/operator/login/start',
)
STAMP = '2026-11-06T02:00:00Z'
START = '2026-11-06T01:59:00Z'
END = '2026-11-06T02:01:00Z'
SENTINEL = 'SYNTHETIC_OAUTH_CODE_AND_STATE_SECRET'


def request(path, method='GET'):
    return {
        'id': 'synthetic-log-id', 'timestamp': STAMP,
        'labels': [
            {'name': 'type', 'value': 'request'},
            {'name': 'method', 'value': method},
            {'name': 'statusCode', 'value': '200'},
            {'name': 'path', 'value': path},
        ],
        'message': SENTINEL,
    }


def both(path, method='GET'):
    row = request(path, method)
    direct = safe_request_row(row)
    window = reconcile([{'hasMore': False, 'logs': [row]}], START, END)
    assert window['unique_requests_in_window'] == 1
    assert window['m0_proven'] is False
    return direct, window['requests'][0], window


class OperatorCeremonyRouteEvidenceTests(unittest.TestCase):
    def test_nine_exact_public_paths_recognized_by_both_helpers(self):
        for path in ROUTES:
            with self.subTest(path=path):
                direct, reconciled, _ = both(path)
                self.assertEqual(direct['path'], path)
                self.assertEqual(reconciled['path'], path)
                self.assertNotIn('query_present', direct)
                self.assertNotIn('query_present', reconciled)

    def test_identification_and_login_callback_queries_always_discarded(self):
        for path in ('/operator/identify/callback', '/operator/login/callback'):
            with self.subTest(path=path):
                url = path + '?code=' + SENTINEL + '&state=' + SENTINEL
                direct, reconciled, whole = both(url)
                self.assertEqual(direct['path'], path)
                self.assertEqual(reconciled['path'], path)
                self.assertNotIn('query_present', direct)
                self.assertNotIn('query_present', reconciled)
                self.assertNotIn(SENTINEL, json.dumps(direct))
                self.assertNotIn(SENTINEL, json.dumps(whole))

    def test_unknown_dynamic_paths_stay_redacted(self):
        for path in ('/operator/enroll/private-identifier-' + SENTINEL,
                     '/operator/identify/arbitrary/' + SENTINEL,
                     '/operator/login/start/' + SENTINEL):
            with self.subTest(path=path):
                direct, reconciled, whole = both(path)
                self.assertEqual(direct['path'], '[redacted-path]')
                self.assertEqual(reconciled['path'], '[redacted-path]')
                self.assertNotIn(SENTINEL, json.dumps(whole))
                self.assertNotIn(SENTINEL, json.dumps(direct))

    def test_literal_fragment_is_not_misclassified_as_exact_route(self):
        for path in ('/operator/enroll#' + SENTINEL,
                     '/operator/identify/callback#' + SENTINEL):
            with self.subTest(path=path):
                direct, reconciled, whole = both(path)
                self.assertEqual(direct['path'], '[redacted-path]')
                self.assertEqual(reconciled['path'], '[redacted-path]')
                self.assertNotIn(SENTINEL, json.dumps(whole))


if __name__ == '__main__':
    unittest.main()
