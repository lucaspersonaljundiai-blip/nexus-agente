"""Trinity: deterministic offline checks for Render's observed boundary anomaly.

No network, credentials, patient records, infrastructure changes or M0 assertion.
The November 5 request timestamp below is a *sanitized provider observation*,
not an assertion that the requested interval was fully covered.
"""
import json
import random
import unittest

import render_window_reconcile as mod

START = '2026-11-05T02:58:46Z'
END = '2026-11-05T03:00:00Z'


def log(identity, timestamp, path='/operator/login/callback?code=SYNTHETIC_SECRET'):
    return {
        'id': identity, 'timestamp': timestamp,
        'labels': [
            {'name': 'type', 'value': 'request'},
            {'name': 'method', 'value': 'GET'},
            {'name': 'statusCode', 'value': '200'},
            {'name': 'path', 'value': path},
        ],
        'message': 'requestIP=SYNTHETIC_PRIVATE_IP',
    }


def page(*rows, more=False):
    return {'hasMore': more, 'logs': list(rows)}


class RealBoundaryAndMetamorphicPrivacy(unittest.TestCase):
    def test_actual_observed_nanos_before_requested_start_is_excluded(self):
        # Observed provider behavior: a response could return this older row
        # despite the requested startTime being 02:58:46Z and hasMore=false.
        older = log('SYNTHETIC_PRIVATE_ID', '2026-11-05T02:58:45.752725535Z')
        result = mod.reconcile([page(older)], START, END)
        self.assertEqual(result['unique_requests_in_window'], 0)
        self.assertEqual(result['excluded_out_of_window'], 1)
        self.assertEqual(result['requests'], [])
        self.assertEqual(result['coverage'], 'not_attested_by_log_cursor')
        self.assertIs(result['m0_proven'], False)
        self.assertNotIn('SYNTHETIC_PRIVATE_ID', json.dumps(result))

    def test_actual_observation_alongside_valid_rows_counts_only_in_window(self):
        rows = [
            log('outside', '2026-11-05T02:58:45.752725535Z'),
            log('start', START, '/operator/login?session=SYNTHETIC_PRIVATE'),
            log('within', '2026-11-05T02:59:59.999999999Z'),
            log('end', END),
        ]
        result = mod.reconcile([page(*rows)], START, END)
        self.assertEqual((result['unique_requests_in_window'],
                          result['excluded_out_of_window']), (2, 2))
        self.assertEqual([r['timestamp_utc'] for r in result['requests']],
                         [START, '2026-11-05T02:59:59.999999999Z'])
        self.assertFalse(result['m0_proven'])

    def test_secret_query_mutation_never_changes_public_callback_classification(self):
        rng = random.Random(20261106)
        letters = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789'
        for index in range(64):
            secret = 'SYNTHETIC_' + ''.join(rng.choices(letters, k=20))
            path = '/operator/login/callback?code=' + secret + '&state=' + secret
            result = mod.reconcile([page(log(str(index), START, path))], START, END)
            output = json.dumps(result, sort_keys=True)
            self.assertEqual(result['requests'][0]['path'], '/operator/login/callback')
            self.assertNotIn('query_present', result['requests'][0])
            self.assertNotIn(secret, output)
            self.assertNotIn(str(index)+'?code', output)
            self.assertFalse(result['m0_proven'])

    def test_dynamic_patient_path_never_preserves_unknown_suffix(self):
        for suffix in ('/patient-01', '/patient-01?token=SYNTHETIC_SECRET',
                       '/private%2Fpath', '/private\npath', '/private#fragment'):
            result = mod.reconcile([page(log('private', START, '/operator/login'+suffix))],
                                   START, END)
            self.assertEqual(result['requests'][0]['path'], '[redacted-path]')
            self.assertNotIn('patient-01', json.dumps(result))
            self.assertFalse(result['m0_proven'])

    def test_same_id_with_different_raw_secret_is_rejected_not_deduped(self):
        a = log('same', START, '/operator/login/callback?code=SYNTHETIC_ALPHA')
        b = log('same', START, '/operator/login/callback?code=SYNTHETIC_BETA')
        with self.assertRaisesRegex(ValueError, 'contradictory_duplicate_log'):
            mod.reconcile([page(a, more=True), page(b)], START, END)

    def test_app_records_cannot_create_fake_requests_or_a_gate_pass(self):
        app = log('app', START)
        app['labels'][0]['value'] = 'app'
        result = mod.reconcile([page(app)], START, END)
        self.assertEqual(result['requests'], [])
        self.assertEqual(result['unique_requests_in_window'], 0)
        self.assertEqual(result['coverage'], 'not_attested_by_log_cursor')
        self.assertIs(result['m0_proven'], False)


if __name__ == '__main__':
    unittest.main(verbosity=2)
