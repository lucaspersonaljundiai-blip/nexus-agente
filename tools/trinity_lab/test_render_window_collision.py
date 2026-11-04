"""NEXUS Trinity: synthetic same-ID collision regression; no real log data."""
import json
import unittest
import render_window_reconcile as mod

START = '2026-11-02T06:00:00Z'
END = '2026-11-02T07:00:00Z'
STAMP = '2026-11-02T06:19:45.123456789Z'


def row(path, identity='test-id'):
    return {'id': identity, 'timestamp': STAMP, 'labels': [
        {'name': 'type', 'value': 'request'},
        {'name': 'method', 'value': 'POST'},
        {'name': 'statusCode', 'value': '503'},
        {'name': 'path', 'value': path},
    ], 'message': 'patient-secrets-synthetic'}


def page(*rows, more=False):
    return {'hasMore': more, 'logs': list(rows)}


class CollisionCases(unittest.TestCase):
    def test_private_route_collision_fails_closed(self):
        with self.assertRaisesRegex(ValueError, '^contradictory_duplicate_log$'):
            mod.reconcile([page(row('/patients/SECRET-ALPHA'), row('/patients/SECRET-BETA'))], START, END)

    def test_query_collision_on_public_route_fails_closed(self):
        with self.assertRaisesRegex(ValueError, '^contradictory_duplicate_log$'):
            mod.reconcile([page(row('/webhooks/whatsapp?token=ALPHA'),
                                row('/webhooks/whatsapp?token=BETA'))], START, END)

    def test_repeated_exact_row_still_deduplicates(self):
        a = row('/patients/SECRET-ALPHA')
        result = mod.reconcile([page(a, more=True), page(a)], START, END)
        self.assertEqual(result['unique_requests_in_window'], 1)
        self.assertEqual(result['duplicates_discarded'], 1)
        self.assertNotIn('SECRET-ALPHA', json.dumps(result))
        self.assertNotIn('patient-secrets', json.dumps(result))

    def test_different_ids_same_redacted_path_not_merged(self):
        result = mod.reconcile([page(row('/patients/SECRET-ALPHA', 'a'),
                                     row('/patients/SECRET-BETA', 'b'))], START, END)
        self.assertEqual(result['unique_requests_in_window'], 2)
        self.assertTrue(all(item['path'] == '[redacted-path]' for item in result['requests']))

    def test_valid_public_path_no_secret(self):
        result = mod.reconcile([page(row('/webhooks/whatsapp?token=SECRET'))], START, END)
        self.assertEqual(result['requests'][0]['path'], '/webhooks/whatsapp')
        self.assertNotIn('SECRET', json.dumps(result))
        self.assertFalse(result['m0_proven'])


if __name__ == '__main__':
    unittest.main(verbosity=2)
