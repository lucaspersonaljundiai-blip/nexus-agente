"""Synthetic regression: an HTTP path with a literal fragment is not route evidence.

This test is offline-only. It never calls Render, Meta, Google, or PostgreSQL.
"""
import json
import unittest

from render_request_evidence import safe_request_row
from render_window_reconcile import reconcile


START = '2026-11-05T18:00:00Z'
END = '2026-11-05T18:10:00Z'
STAMP = '2026-11-05T18:02:00Z'


def request(path, identity='synthetic-id'):
    return {
        'id': identity,
        'timestamp': STAMP,
        'labels': [
            {'name': 'type', 'value': 'request'},
            {'name': 'method', 'value': 'GET'},
            {'name': 'statusCode', 'value': '200'},
            {'name': 'path', 'value': path},
        ],
        'message': 'SYNTHETIC_PRIVATE_MESSAGE',
    }


class LiteralFragmentRouteTests(unittest.TestCase):
    def test_exporter_rejects_fragment_route_impersonation(self):
        # urlsplit normally drops a literal fragment before matching the path.
        # Such a request target cannot attest that this exact public route ran.
        for path in (
            '/webhooks/whatsapp#SYNTHETIC_PRIVATE',
            '/operator/calendar/read#SYNTHETIC_PRIVATE',
            '/oauth/google/callback?code=SYNTHETIC_PRIVATE#fragment',
            '/webhooks/whatsapp?token=SYNTHETIC_PRIVATE#fragment',
            '/webhooks/whatsapp#',
        ):
            with self.subTest(path=path.split('#', 1)[0]):
                safe = safe_request_row(request(path))
                self.assertEqual(safe['path'], '[redacted-path]')
                self.assertNotIn('query_present', safe)
                self.assertNotIn('SYNTHETIC_PRIVATE', repr(safe))
        normal = safe_request_row(request('/webhooks/whatsapp?token=SYNTHETIC_PRIVATE'))
        self.assertEqual(normal['path'], '/webhooks/whatsapp')
        self.assertNotIn('SYNTHETIC_PRIVATE', repr(normal))

    def test_reconciler_does_not_attest_fragment_as_known_route(self):
        paths = (
            '/webhooks/whatsapp#SYNTHETIC_PRIVATE',
            '/operator/calendar/read?state=SYNTHETIC_PRIVATE#fragment',
            '/oauth/google/callback#',
        )
        for i, path in enumerate(paths):
            with self.subTest(index=i):
                page = {'hasMore': False, 'logs': [request(path, f'synthetic-id-{i}')]}
                summary = reconcile([page], START, END)
                self.assertEqual(summary['unique_requests_in_window'], 1)
                self.assertEqual(summary['requests'][0]['path'], '[redacted-path]')
                self.assertNotIn('query_present', summary['requests'][0])
                self.assertNotIn('SYNTHETIC_PRIVATE', json.dumps(summary))
                self.assertFalse(summary['m0_proven'])

    def test_ordinary_query_still_maps_to_public_route(self):
        path = '/operator/calendar/read?token=SYNTHETIC_PRIVATE'
        safe = safe_request_row(request(path))
        self.assertEqual(safe['path'], '/operator/calendar/read')
        self.assertTrue(safe['query_present'])
        self.assertNotIn('SYNTHETIC_PRIVATE', repr(safe))
        summary = reconcile([{'hasMore': False, 'logs': [request(path)]}], START, END)
        self.assertEqual(summary['requests'][0]['path'], '/operator/calendar/read')
        self.assertTrue(summary['requests'][0]['query_present'])
        self.assertNotIn('SYNTHETIC_PRIVATE', json.dumps(summary))


if __name__ == '__main__':
    unittest.main()
