"""Synthetic privacy and boundary regressions for the offline Render reconciler."""
import contextlib
import io
import json
import sys
import unittest

import render_window_reconcile as tool

START = '2026-11-01T22:02:53Z'
END = '2026-11-01T22:07:27Z'


def row(identity, stamp, path='/webhooks/whatsapp?token=SENSITIVE', status='503', kind='request'):
    return {'id': identity, 'timestamp': stamp,
            'labels': [{'name': 'type', 'value': kind},
                       {'name': 'method', 'value': 'POST'},
                       {'name': 'path', 'value': path},
                       {'name': 'statusCode', 'value': status}],
            'message': 'clientIP=SENSITIVE requestID=SENSITIVE userAgent=SENSITIVE'}


def envelope(*rows, more=False):
    return {'hasMore': more, 'logs': list(rows),
            'nextEndTime': '2026-11-01T22:02:54.228528721Z'}


class RenderWindowTests(unittest.TestCase):
    def test_strict_nanosecond_order(self):
        self.assertEqual(tool.utc_nanos('2026-11-01T22:02:52.426983733Z') + 1,
                         tool.utc_nanos('2026-11-01T22:02:52.426983734Z'))

    def test_non_ascii_status_and_utc_fraction_fail_closed(self):
        # A visual HTTP 200 containing Unicode digits must not be counted.
        good = tool.reconcile([envelope(row('good', '2026-11-01T22:03:00Z',
                                           status='200'))], START, END)
        self.assertEqual(good['requests'][0]['status'], 200)
        for invalid_status in ('2\\u0660\\u0660', '2\\uff10\\uff10'):
            with self.subTest(status=repr(invalid_status)), self.assertRaises(ValueError):
                tool.reconcile([envelope(row('bad', '2026-11-01T22:03:00Z',
                                             status=invalid_status))], START, END)
        with self.assertRaises(ValueError):
            tool.utc_nanos('2026-11-01T22:03:00.\\u0661Z')

    def test_impossible_timestamp_rejected(self):
        for value in ('2026-02-30T01:00:00Z', '2026-11-01T22:02:53+00:00',
                      '2026-11-01T22:02:53.1234567891Z', None):
            with self.subTest(value=value), self.assertRaises(ValueError):
                tool.utc_nanos(value)

    def test_actual_render_boundary_anomaly_is_excluded(self):
        # Sanitized transcription of the real LAB boundary anomaly (1 Nov).
        old = row('old', '2026-11-01T22:02:52.426983733Z')
        d = tool.reconcile([envelope(old)], START, END)
        self.assertEqual(d['unique_requests_in_window'], 0)
        self.assertEqual(d['excluded_out_of_window'], 1)
        self.assertEqual(d['coverage'], 'not_attested_by_log_cursor')

    def test_upper_bound_exclusive(self):
        d = tool.reconcile([envelope(row('at-end', END))], START, END)
        self.assertEqual(d['unique_requests_in_window'], 0)
        self.assertEqual(d['excluded_out_of_window'], 1)

    def test_inclusive_start(self):
        d = tool.reconcile([envelope(row('at-start', START))], START, END)
        self.assertEqual(d['unique_requests_in_window'], 1)

    def test_repeated_log_id_not_second_request(self):
        entry = row('same', '2026-11-01T22:03:00Z')
        d = tool.reconcile([envelope(entry, more=True), envelope(entry)], START, END)
        self.assertEqual(d['unique_requests_in_window'], 1)
        self.assertEqual(d['duplicates_discarded'], 1)

    def test_identical_time_separate_log_ids_count_separately(self):
        a = row('a', '2026-11-01T22:03:00Z')
        b = row('b', '2026-11-01T22:03:00Z')
        d = tool.reconcile([envelope(a, b)], START, END)
        self.assertEqual(d['unique_requests_in_window'], 2)

    def test_conflicting_log_id_rejected(self):
        a = row('same', '2026-11-01T22:03:00Z')
        b = row('same', '2026-11-01T22:03:01Z')
        with self.assertRaises(ValueError):
            tool.reconcile([envelope(a, b)], START, END)

    def test_incomplete_page_rejected(self):
        with self.assertRaises(ValueError):
            tool.reconcile([envelope(more=True)], START, END)
        with self.assertRaises(ValueError):
            tool.reconcile([{'logs': []}], START, END)

    def test_upstream_error_envelope_rejected(self):
        with self.assertRaises(ValueError):
            tool.reconcile([{'logs': [], 'hasMore': False, 'error': 'secret'}], START, END)

    def test_duplicate_critical_labels_rejected(self):
        a = row('a', '2026-11-01T22:03:00Z')
        a['labels'].append({'name': 'statusCode', 'value': '200'})
        with self.assertRaises(ValueError):
            tool.reconcile([envelope(a)], START, END)

    def test_safe_output_does_not_leak_message_query_ids(self):
        d = tool.reconcile([envelope(row('secret-id', '2026-11-01T22:03:00Z'))], START, END)
        s = json.dumps(d)
        for secret in ('SENSITIVE', 'secret-id', 'requestID', 'clientIP', '?token='):
            self.assertNotIn(secret, s)
        self.assertEqual(d['requests'][0]['path'], '/webhooks/whatsapp')
        self.assertFalse(d['m0_proven'])

    def test_unknown_path_is_redacted(self):
        d = tool.reconcile([envelope(row('a', '2026-11-01T22:03:00Z', '/patients/patient-001'))], START, END)
        self.assertEqual(d['requests'][0]['path'], '[redacted-path]')

    def test_unrelated_app_record_not_counted(self):
        d = tool.reconcile([envelope(row('app', '2026-11-01T22:03:00Z', kind='app'))], START, END)
        self.assertEqual(d['unique_requests_in_window'], 0)

    def test_empty_window_does_not_prove_m0(self):
        d = tool.reconcile([envelope()], START, END)
        self.assertEqual(d['unique_requests_in_window'], 0)
        self.assertFalse(d['m0_proven'])
        self.assertEqual(d['coverage'], 'not_attested_by_log_cursor')

    def test_cli_duplicate_pagination_key_fails_closed(self):
        # Last-value-wins JSON would conceal a first hasMore=true.
        payload = '{"hasMore":true,"hasMore":false,"logs":[],"secret":"PRIVATE"}'
        old_stdin = sys.stdin
        try:
            sys.stdin = io.StringIO(payload)
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                code = tool.main([START, END])
            self.assertEqual(code, 2)
            self.assertEqual(json.loads(output.getvalue())['error'], 'invalid_input')
            self.assertNotIn('PRIVATE', output.getvalue())
        finally:
            sys.stdin = old_stdin

    def test_cli_nested_duplicate_json_key_rejected(self):
        payload = ('{"hasMore":false,"logs":[{"id":"sample",'
                   '"timestamp":"2026-11-01T22:03:00Z","labels":['
                   '{"name":"type","value":"request"},'
                   '{"name":"method","value":"POST"},'
                   '{"name":"path","value":"/webhooks/whatsapp"},'
                   '{"name":"statusCode","value":"200","value":"503"}]}]}')
        old_stdin = sys.stdin
        try:
            sys.stdin = io.StringIO(payload)
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                code = tool.main([START, END])
            self.assertEqual(code, 2)
            self.assertEqual(json.loads(output.getvalue())['error'], 'invalid_input')
        finally:
            sys.stdin = old_stdin

    def test_cli_complete_unambiguous_page_still_succeeds(self):
        payload = json.dumps(envelope(row('safe-id', '2026-11-01T22:03:00Z')))
        old_stdin = sys.stdin
        try:
            sys.stdin = io.StringIO(payload)
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                code = tool.main([START, END])
            self.assertEqual(code, 0)
            self.assertEqual(json.loads(output.getvalue())['unique_requests_in_window'], 1)
            self.assertNotIn('safe-id', output.getvalue())
        finally:
            sys.stdin = old_stdin

    def test_cli_error_is_generic(self):
        old_stdin = sys.stdin
        try:
            sys.stdin = io.StringIO('{"hasMore":true,"logs":[],"secret":"PRIVATE"}')
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                code = tool.main([START, END])
            self.assertEqual(code, 2)
            self.assertNotIn('PRIVATE', output.getvalue())
            self.assertEqual(json.loads(output.getvalue())['error'], 'invalid_input')
        finally:
            sys.stdin = old_stdin


    def test_missing_log_type_fails_closed(self):
        entry = row('no-type', '2026-11-01T22:03:00Z')
        entry['labels'] = [label for label in entry['labels'] if label['name'] != 'type']
        with self.assertRaisesRegex(ValueError, 'missing_log_type'):
            tool.reconcile([envelope(entry)], START, END)

    def test_cli_missing_log_type_is_generic_error_without_leak(self):
        entry = row('SYNTHETIC_SECRET', '2026-11-01T22:03:00Z')
        entry['labels'] = [label for label in entry['labels'] if label['name'] != 'type']
        old_stdin = sys.stdin
        try:
            sys.stdin = io.StringIO(json.dumps(envelope(entry)))
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                code = tool.main([START, END])
            self.assertEqual(code, 2)
            self.assertEqual(json.loads(output.getvalue()), {'requests': [], 'error': 'invalid_input'})
            self.assertNotIn('SYNTHETIC_SECRET', output.getvalue())
        finally:
            sys.stdin = old_stdin


    def test_cli_top_level_errors_with_pages_rejected(self):
        payload = {'pages': [envelope()], 'errors': ['SENSITIVE_BACKEND_FAILURE']}
        self._check_cli_payload_rejected(payload)

    def test_cli_top_level_hasmore_with_pages_rejected(self):
        payload = {'pages': [envelope()], 'hasMore': True,
                   'secret': 'SENSITIVE_PAGINATION'}
        self._check_cli_payload_rejected(payload)

    def test_cli_mixed_page_and_log_envelopes_rejected(self):
        payload = {'pages': [envelope()], 'logs': [], 'hasMore': False}
        self._check_cli_payload_rejected(payload)

    def test_cli_unambiguous_pages_wrapper_preserved(self):
        old_stdin = sys.stdin
        try:
            sys.stdin = io.StringIO(json.dumps({'pages': [envelope()]}))
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                code = tool.main([START, END])
            self.assertEqual(code, 0)
            self.assertEqual(json.loads(output.getvalue())['unique_requests_in_window'], 0)
        finally:
            sys.stdin = old_stdin

    def _check_cli_payload_rejected(self, payload):
        old_stdin = sys.stdin
        try:
            sys.stdin = io.StringIO(json.dumps(payload))
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                code = tool.main([START, END])
            self.assertEqual(code, 2)
            self.assertEqual(json.loads(output.getvalue()), {'error': 'invalid_input', 'requests': []})
            self.assertNotIn('SENSITIVE', output.getvalue())
        finally:
            sys.stdin = old_stdin


if __name__ == '__main__':
    unittest.main(verbosity=2)
