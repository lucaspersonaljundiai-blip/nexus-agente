"""Offline deterministic Render reconciliation; synthetic rows, no provider calls."""
import json
import unittest

import render_window_reconcile as tool

START = '2026-11-08T07:00:00Z'
END = '2026-11-08T09:00:00Z'


def request(identity, stamp, method='POST', path='/webhooks/whatsapp?private=SYNTHETIC_SECRET', status='503'):
    return {'id': identity, 'timestamp': stamp,
            'message': 'patient=SYNTHETIC_SECRET',
            'labels': [{'name': 'type', 'value': 'request'},
                       {'name': 'method', 'value': method},
                       {'name': 'path', 'value': path},
                       {'name': 'statusCode', 'value': status}]}


def page(*rows, more=False):
    return {'hasMore': more, 'logs': list(rows)}


class CanonicalEqualTimeOrderTests(unittest.TestCase):
    def test_equal_nanoseconds_different_facts_independent_of_page_order(self):
        stamp = '2026-11-08T08:01:02.123456789Z'
        a = request('private_a', stamp, 'GET', '/healthz', '200')
        b = request('private_b', stamp, 'POST', '/webhooks/whatsapp?x=SYNTHETIC_SECRET')
        left = tool.reconcile([page(a, more=True), page(b)], START, END)
        right = tool.reconcile([page(b, more=True), page(a)], START, END)
        self.assertEqual(left, right)
        self.assertEqual(left['unique_requests_in_window'], 2)
        self.assertEqual(left['coverage'], 'not_attested_by_log_cursor')
        self.assertFalse(left['m0_proven'])
        self.assertNotIn('SYNTHETIC_SECRET', json.dumps(left))
        self.assertNotIn('private_a', json.dumps(left))

    def test_equal_instants_different_utc_spellings_are_canonical(self):
        a = request('private_a', '2026-11-08T08:01:02.1Z')
        b = request('private_b', '2026-11-08T08:01:02.100000000Z')
        first = tool.reconcile([page(a, b)], START, END)
        second = tool.reconcile([page(b, a)], START, END)
        self.assertEqual(first, second)
        self.assertEqual(first['unique_requests_in_window'], 2)
        self.assertEqual(len(first['requests']), 2)
        self.assertNotIn('SYNTHETIC_SECRET', json.dumps(first))

    def test_exact_sanitized_ties_do_not_expose_distinct_private_paths(self):
        stamp = '2026-11-08T08:01:02Z'
        a = request('private_a', stamp, path='/patients/SYNTHETIC_SECRET_A')
        b = request('private_b', stamp, path='/patients/SYNTHETIC_SECRET_B')
        first = tool.reconcile([page(a, b)], START, END)
        second = tool.reconcile([page(b, a)], START, END)
        self.assertEqual(first, second)
        self.assertEqual(first['requests'][0]['path'], '[redacted-path]')
        self.assertNotIn('SYNTHETIC_SECRET', json.dumps(first))


    def test_duplicate_id_equivalent_utc_spellings_page_permutation(self):
        # One Render ID, two syntactically different timestamps for one UTC instant.
        # Private raw paths/ids must not affect the exported JSON.
        a = request('SYNTHETIC_PRIVATE_ID', '2026-11-08T08:01:02.1Z',
                    method='GET', path='/healthz?token=SYNTHETIC_SECRET', status='200')
        b = request('SYNTHETIC_PRIVATE_ID', '2026-11-08T08:01:02.100000000Z',
                    method='GET', path='/healthz?token=SYNTHETIC_SECRET', status='200')
        first = tool.reconcile([page(a, more=True), page(b)], START, END)
        second = tool.reconcile([page(b, more=True), page(a)], START, END)
        self.assertEqual(first, second)
        self.assertEqual(first['unique_requests_in_window'], 1)
        self.assertEqual(first['duplicates_discarded'], 1)
        self.assertEqual(first['requests'][0]['path'], '/healthz')
        self.assertFalse(first['m0_proven'])
        self.assertNotIn('SYNTHETIC_PRIVATE_ID', json.dumps(first))
        self.assertNotIn('SYNTHETIC_SECRET', json.dumps(first))

    def test_duplicate_id_distinct_instant_still_fails_closed(self):
        a = request('SYNTHETIC_PRIVATE_ID', '2026-11-08T08:01:02.1Z')
        b = request('SYNTHETIC_PRIVATE_ID', '2026-11-08T08:01:02.2Z')
        with self.assertRaisesRegex(ValueError, '^contradictory_duplicate_log
    unittest.main(verbosity=2)
):
            tool.reconcile([page(a, b)], START, END)

    def test_unique_id_keeps_original_timestamp_representation(self):
        stamp = '2026-11-08T08:01:02.1Z'
        result = tool.reconcile([page(request('SYNTHETIC_PRIVATE_ID', stamp))], START, END)
        self.assertEqual(result['requests'][0]['timestamp_utc'], stamp)


if __name__ == '__main__':
    unittest.main(verbosity=2)
