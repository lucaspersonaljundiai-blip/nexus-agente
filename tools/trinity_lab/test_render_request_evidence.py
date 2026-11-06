"""Purely synthetic negative checks; never fetch Render, OAuth, or patient data."""
import contextlib
import io
import json
import unittest
from unittest.mock import patch

from render_request_evidence import main, safe_request_row, safe_request_rows


def request(path, **overrides):
    labels = {'type': 'request', 'method': 'GET', 'statusCode': '200', 'path': path}
    labels.update(overrides)
    return {
        'timestamp': '2026-10-29T10:50:38.836901509Z',
        'message': 'clientIP="192.0.2.1" requestID="private-id" userAgent="private-UA"',
        'labels': [{'name': key, 'value': value} for key, value in labels.items()],
        'id': 'private-log-id',
    }


class RenderRequestEvidenceTests(unittest.TestCase):
    def test_oauth_callback_redacts_query_and_all_metadata(self):
        row = request('/operator/login/callback?code=VERY_PRIVATE_CODE&state=PRIVATE_STATE&authuser=1')
        actual = safe_request_row(row)
        self.assertEqual(actual, {'method': 'GET', 'path': '/operator/login/callback',
                                  'status': 200, 'timestamp_utc': row['timestamp']})
        self.assertNotIn('PRIVATE', repr(actual))
        self.assertNotIn('192.0.2.1', repr(actual))
        self.assertNotIn('private-id', repr(actual))

    def test_unknown_patient_path_redacted(self):
        actual = safe_request_row(request('/patient/secret-id/jane?token=PRIVATE'))
        self.assertEqual(actual['path'], '[redacted-path]')

    def test_malformed_url_authority_redacted(self):
        actual = safe_request_row(request('//[PRIVATE?code=SECRET'))
        self.assertEqual(actual['path'], '[redacted-path]')

    def test_read_landing_query_presence_without_query_disclosure(self):
        for path, present in (
            ('/operator/calendar/read', False),
            ('/operator/calendar/read?utm_source=SYNTHETIC_TRACKING', True),
            ('/operator/calendar/read?state=SYNTHETIC_SECRET', True),
        ):
            with self.subTest(present=present):
                actual = safe_request_row(request(path, statusCode='400'))
                self.assertEqual(actual['path'], '/operator/calendar/read')
                self.assertEqual(actual['status'], 400)
                self.assertIs(actual['query_present'], present)
                self.assertNotIn('SYNTHETIC_', repr(actual))
                self.assertNotIn('utm_source', repr(actual))
        callback = safe_request_row(request('/oauth/google/callback?code=SYNTHETIC_SECRET'))
        self.assertNotIn('query_present', callback)

    def test_known_calendar_path_is_safe(self):
        self.assertEqual(safe_request_row(request('/operator/calendar/read/start',
                    method='POST', statusCode='200'))['path'], '/operator/calendar/read/start')

    def test_healthz_liveness_route_preserves_only_literal_path(self):
        # /healthz 200 is process liveness, never evidence of supervisor/M0 readiness.
        row = request('/healthz?token=PRIVATE_SYNTHETIC', method='GET', statusCode='200')
        expected = {'method': 'GET', 'path': '/healthz', 'status': 200,
                    'timestamp_utc': row['timestamp']}
        self.assertEqual(safe_request_row(row), expected)
        for unsafe in ('/healthz/patient-private', '/healthzExtra'):
            with self.subTest(unsafe=unsafe):
                self.assertEqual(safe_request_row(request(unsafe))['path'], '[redacted-path]')
        output = io.StringIO()
        with patch('sys.stdin', io.StringIO(json.dumps({'logs': [row], 'hasMore': False}))), \
                contextlib.redirect_stdout(output):
            code = main()
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(output.getvalue()), {'requests': [expected]})
        self.assertNotIn('PRIVATE_SYNTHETIC', output.getvalue())
        self.assertNotIn('private-id', output.getvalue())

    def test_read_check_preserves_diagnostic_route_only(self):
        row = request('/operator/calendar/read/check?patient=PRIVATE_PATIENT',
                      method='POST', statusCode='503')
        actual = safe_request_row(row)
        self.assertEqual(actual['path'], '/operator/calendar/read/check')
        self.assertEqual(actual['status'], 503)
        self.assertNotIn('PRIVATE', repr(actual))

    def test_write_enrollment_routes_preserve_only_exact_path(self):
        paths = ('/operator/calendar/write/session', '/operator/calendar/write/start',
                 '/operator/calendar/write/callback')
        for endpoint in paths:
            with self.subTest(endpoint=endpoint):
                actual = safe_request_row(request(endpoint + '?code=PRIVATE_CODE&state=PRIVATE_STATE'))
                self.assertEqual(actual['path'], endpoint)
                self.assertNotIn('PRIVATE_', repr(actual))

    def test_pilot_config_evidence_routes_preserve_only_exact_paths(self):
        # Paths observed in LAB; do not export query, metadata or arbitrary subpaths.
        for endpoint in ('/operator/pilot/config/session', '/operator/pilot/config/approve'):
            with self.subTest(endpoint=endpoint):
                row = request(endpoint + '?code=PRIVATE_CODE&state=PRIVATE_STATE',
                              method='POST', statusCode='200')
                actual = safe_request_row(row)
                self.assertEqual(actual, {
                    'method': 'POST', 'path': endpoint, 'status': 200,
                    'timestamp_utc': row['timestamp']})
                self.assertNotIn('PRIVATE', repr(actual))
                self.assertNotIn('192.0.2.1', repr(actual))
                for suffix in ('/private-patient', 'Extra'):
                    dangerous = safe_request_row(request(endpoint + suffix + '?token=PRIVATE'))
                    self.assertEqual(dangerous['path'], '[redacted-path]')

    def test_supervisor_status_route_visible_without_sensitive_query(self):
        # The protected supervisor page's 403 is useful for the M0 START audit.
        # Only the exact static route is public; never export its query or metadata.
        # A normal query on the exact route is safe to classify, but its
        # value must never appear in the exported evidence.
        row = request('/operator/pilot/supervisor?code=PRIVATE_SYNTHETIC',
                      method='GET', statusCode='403')
        actual = safe_request_row(row)
        self.assertEqual(actual, {'method': 'GET', 'path': '/operator/pilot/supervisor',
                                  'status': 403, 'timestamp_utc': row['timestamp']})
        self.assertNotIn('PRIVATE_SYNTHETIC', repr(actual))
        self.assertNotIn('192.0.2.1', repr(actual))

        # A literal '#' cannot attest that this precise route was requested.
        # Match the fail-closed exporter and the dedicated fragment regressions.
        fragment = request('/operator/pilot/supervisor?code=PRIVATE_SYNTHETIC#PRIVATE_SYNTHETIC',
                           method='GET', statusCode='403')
        fragment_safe = safe_request_row(fragment)
        self.assertEqual(fragment_safe, {'method': 'GET', 'path': '[redacted-path]',
                                         'status': 403, 'timestamp_utc': fragment['timestamp']})
        self.assertNotIn('query_present', fragment_safe)
        self.assertNotIn('PRIVATE_SYNTHETIC', repr(fragment_safe))
        for path in ('/operator/pilot/supervisor/private-patient',
                     '/operator/pilot/supervisorExtra?code=PRIVATE_SYNTHETIC',
                     '/operator/pilot/PRIVATE_SYNTHETIC',
                     '/operator/pilot/\nsupervisor'):
            with self.subTest(path=path):
                self.assertEqual(safe_request_row(request(path))['path'], '[redacted-path]')

    def test_cli_supervisor_status_route_does_not_echo_query(self):
        payload = {'logs': [request('/operator/pilot/supervisor?code=PRIVATE_SYNTHETIC',
                                    method='GET', statusCode='403')], 'hasMore': False}
        stdout = io.StringIO()
        with patch('sys.stdin', io.StringIO(json.dumps(payload))), contextlib.redirect_stdout(stdout):
            code = main()
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(stdout.getvalue())['requests'][0]['path'],
                         '/operator/pilot/supervisor')
        self.assertNotIn('PRIVATE_SYNTHETIC', stdout.getvalue())
        self.assertNotIn('private-id', stdout.getvalue())

    def test_google_callback_query_sanitized(self):
        actual = safe_request_row(request('/oauth/google/callback?code=PRIVATE_CODE&state=PRIVATE_STATE'))
        self.assertEqual(actual['path'], '/oauth/google/callback')
        self.assertNotIn('PRIVATE', repr(actual))

    def test_path_prefixes_and_suspicious_segments_fail_closed(self):
        for endpoint in ('/operator/calendar/write/callback/patient42',
                         '/operator/calendar/read/check/secret',
                         '/oauth/google/callback/token',
                         '/operator/calendar/write/unknown?code=SECRET'):
            with self.subTest(endpoint=endpoint):
                actual = safe_request_row(request(endpoint))
                self.assertEqual(actual['path'], '[redacted-path]')
                self.assertNotIn('SECRET', repr(actual))

    def test_input_with_non_request_type_skipped(self):
        self.assertIsNone(safe_request_row(request('/operator/login', type='app')))

    def test_unicode_decimal_metadata_is_rejected(self):
        # Python's regex \\d and int() otherwise accept non-ASCII decimal
        # digits that are not canonical Render HTTP statuses or UTC stamps.
        valid = safe_request_row(request('/operator/login', statusCode='200'))
        self.assertEqual(valid['status'], 200)
        for invalid_status in ('2\\u0660\\u0660', '2\\uff10\\uff10'):
            with self.subTest(status=repr(invalid_status)):
                self.assertIsNone(safe_request_row(
                    request('/operator/login', statusCode=invalid_status)))
        bad_stamp = request('/operator/login')
        bad_stamp['timestamp'] = '2026-10-29T10:50:38.\\u0661Z'
        self.assertNotIn('timestamp_utc', safe_request_row(bad_stamp))

    def test_bad_status_or_method_skipped(self):
        self.assertIsNone(safe_request_row(request('/operator/login', statusCode='200; secret')))
        self.assertIsNone(safe_request_row(request('/operator/login', method='G\nET')))

    def test_direct_api_rejects_non_object_label_after_valid_request(self):
        # The CLI already rejected malformed labels, but the helper could
        # silently accept four valid critical fields alongside one bad entry.
        original = request('/webhooks/whatsapp?token=SYNTHETIC_SECRET',
                           method='POST', statusCode='503')
        valid = safe_request_row(original)
        self.assertEqual((valid['path'], valid['status']), ('/webhooks/whatsapp', 503))
        for invalid in (None, 'SYNTHETIC_SECRET', False, 7, []):
            with self.subTest(label_type=type(invalid).__name__):
                tainted = {**original, 'labels': original['labels'] + [invalid]}
                self.assertIsNone(safe_request_row(tainted))
        self.assertNotIn('SYNTHETIC_SECRET', repr(valid))

    def test_malformed_rows_fail_closed(self):
        self.assertIsNone(safe_request_row({'labels': 'secret'}))
        self.assertIsNone(safe_request_row({'labels': [None, {'name': 'type', 'value': 'request'}]}))
        self.assertEqual(safe_request_rows({'logs': []}), [])

    def test_invalid_timestamp_omitted(self):
        row = request('/operator/login')
        row['timestamp'] = '2026-10-29T10:00Z\nPRIVATE'
        self.assertNotIn('timestamp_utc', safe_request_row(row))

    def test_impossible_utc_timestamps_omitted_without_losing_request(self):
        row = request('/webhooks/whatsapp?token=PRIVATE', method='POST', statusCode='503')
        invalid = ('2026-99-99T29:99:99Z', '2026-02-29T12:00:00Z',
                   '2026-13-01T10:00:00Z', '2026-10-30T25:00:00Z',
                   '2026-10-30T00:61:00Z', '0000-01-01T12:00:00Z')
        for timestamp in invalid:
            with self.subTest(timestamp=timestamp):
                actual = safe_request_row({**row, 'timestamp': timestamp})
                self.assertNotIn('timestamp_utc', actual)
                self.assertEqual(actual['path'], '/webhooks/whatsapp')
                self.assertEqual(actual['status'], 503)
                self.assertNotIn('PRIVATE', repr(actual))

    def test_timestamp_precision_matches_reconciler_nanoseconds(self):
        # The window reconciler accepts at most 9 fractional digits.
        # datetime.fromisoformat would silently accept and truncate longer values.
        row = request('/webhooks/whatsapp?token=SYNTHETIC_SECRET')
        for fractional in ('1234567890', '123456789012', '1' * 30):
            with self.subTest(fractional_digits=len(fractional)):
                actual = safe_request_row({**row, 'timestamp':
                                           f'2026-11-05T15:00:00.{fractional}Z'})
                self.assertNotIn('timestamp_utc', actual)
                self.assertEqual(actual['path'], '/webhooks/whatsapp')
                self.assertNotIn('SYNTHETIC_SECRET', repr(actual))
        for fractional in ('1', '123456789'):
            with self.subTest(accepted_digits=len(fractional)):
                stamp = f'2026-11-05T15:00:00.{fractional}Z'
                self.assertEqual(safe_request_row({**row, 'timestamp': stamp})['timestamp_utc'],
                                 stamp)

    def test_real_utc_calendar_dates_and_nanosecond_timestamp_kept(self):
        row = request('/webhooks/whatsapp?token=PRIVATE')
        for timestamp in ('2024-02-29T23:59:59Z',
                          '2026-10-30T03:08:13.858Z',
                          '2026-10-30T03:08:13.858901509Z'):
            with self.subTest(timestamp=timestamp):
                actual = safe_request_row({**row, 'timestamp': timestamp})
                self.assertEqual(actual['timestamp_utc'], timestamp)
                self.assertNotIn('PRIVATE', repr(actual))

    def test_list_drops_other_log_types(self):
        rows = [request('/operator/login/callback?code=SECRET'), request('/operator/login', type='app')]
        self.assertEqual(len(safe_request_rows(rows)), 1)
        self.assertNotIn('SECRET', repr(safe_request_rows(rows)))

    def test_duplicate_critical_labels_are_rejected(self):
        row = request('/operator/calendar/write/callback?code=SECRET')
        for name, value in (('statusCode', '503'), ('path', '/operator/login'),
                            ('statusCode', '200'), ('type', 'app'), ('method', 'POST')):
            with self.subTest(name=name, value=value):
                modified = {**row, 'labels': row['labels'] + [{'name': name, 'value': value}]}
                self.assertIsNone(safe_request_row(modified))

    def test_cli_rejects_bad_envelopes_without_leaking_values(self):
        cases = (
            ('{"error": "PRIVATE_UNAUTHORIZED"}', 2, {'requests': [], 'error': 'invalid_input'}),
            ('{"logs": {"secret": "PRIVATE"}, "hasMore": false}', 2, {'requests': [], 'error': 'invalid_input'}),
            ('null', 2, {'requests': [], 'error': 'invalid_input'}),
            ('{"logs": []}', 2, {'requests': [], 'error': 'invalid_input'}),
            ('{"logs": [], "hasMore": false}', 0, {'requests': []}),
            ('[]', 2, {'requests': [], 'error': 'invalid_input'}),
        )
        for input_json, expected_rc, expected_result in cases:
            with self.subTest(input_json=input_json[:20]):
                stream = io.StringIO()
                with patch('sys.stdin', io.StringIO(input_json)), contextlib.redirect_stdout(stream):
                    actual_rc = main()
                self.assertEqual(actual_rc, expected_rc)
                self.assertEqual(json.loads(stream.getvalue()), expected_result)
                self.assertNotIn('PRIVATE', stream.getvalue())

    def test_cli_rejects_unpaginated_raw_list_without_leaking_details(self):
        # Extracting only `logs` discards Render's hasMore marker. A partial
        # page, including an empty one, must never become a false zero count.
        for rows in ([], [request('/webhooks/whatsapp?code=PRIVATE_SYNTHETIC',
                                  method='POST', statusCode='503')]):
            with self.subTest(rows=len(rows)):
                stdout = io.StringIO()
                with patch('sys.stdin', io.StringIO(json.dumps(rows))), \
                        contextlib.redirect_stdout(stdout):
                    code = main()
                self.assertEqual(code, 2)
                self.assertEqual(json.loads(stdout.getvalue()),
                                 {'requests': [], 'error': 'invalid_input'})
                self.assertNotIn('PRIVATE_SYNTHETIC', stdout.getvalue())
                self.assertNotIn('private-id', stdout.getvalue())

    def test_cli_rejects_malformed_log_records_instead_of_claiming_zero_requests(self):
        malformed_pages = (
            {'logs': [{'labels': 'PRIVATE_INVALID_RECORD'}], 'hasMore': False},
            {'logs': [None], 'hasMore': False},
            {'logs': [request('/operator/login'), {'labels': {'type': 'request'}}], 'hasMore': False},
        )
        for page in malformed_pages:
            with self.subTest(page_type=type(page['logs'][-1]).__name__):
                stdout = io.StringIO()
                with patch('sys.stdin', io.StringIO(json.dumps(page))), contextlib.redirect_stdout(stdout):
                    code = main()
                self.assertEqual(code, 2)
                self.assertEqual(json.loads(stdout.getvalue()), {'requests': [], 'error': 'invalid_input'})
                self.assertNotIn('PRIVATE', stdout.getvalue())

    def test_cli_rejects_discarded_request_rows_instead_of_false_zero(self):
        baseline = request('/webhooks/whatsapp?code=PRIVATE', method='POST', statusCode='503')
        cases = {
            'invalid_http_status': request('/webhooks/whatsapp', statusCode='PRIVATE_BAD'),
            'invalid_method': request('/webhooks/whatsapp', method='G\nET'),
            'missing_status': {**baseline, 'labels': [x for x in baseline['labels']
                                                  if x['name'] != 'statusCode']},
            'duplicated_status': {**baseline, 'labels': baseline['labels'] +
                                  [{'name': 'statusCode', 'value': '200'}]},
            'duplicated_type': {**baseline, 'labels': baseline['labels'] +
                                [{'name': 'type', 'value': 'app'}]},
            'missing_type': {**baseline, 'labels': [x for x in baseline['labels']
                                                if x['name'] != 'type']},
            'non_object_label': {**baseline, 'labels': baseline['labels'] + ['PRIVATE_LABEL']},
        }
        for name, bad_row in cases.items():
            with self.subTest(case=name):
                stdout = io.StringIO()
                payload = {'logs': [request('/operator/login', type='app'), bad_row], 'hasMore': False}
                with patch('sys.stdin', io.StringIO(json.dumps(payload))), contextlib.redirect_stdout(stdout):
                    exit_code = main()
                self.assertEqual(exit_code, 2)
                self.assertEqual(json.loads(stdout.getvalue()),
                                 {'error': 'invalid_input', 'requests': []})
                self.assertNotIn('PRIVATE', stdout.getvalue())

    def test_cli_preserves_real_request_503_and_skips_app_logs(self):
        page = {'logs': [request('/webhooks/whatsapp?token=PRIVATE',
                                 method='POST', statusCode='503'),
                         request('/operator/login', type='app')], 'hasMore': False}
        stdout = io.StringIO()
        with patch('sys.stdin', io.StringIO(json.dumps(page))), contextlib.redirect_stdout(stdout):
            exit_code = main()
        self.assertEqual(exit_code, 0)
        self.assertEqual(json.loads(stdout.getvalue()), {'requests': [
            {'method': 'POST', 'path': '/webhooks/whatsapp', 'status': 503,
             'timestamp_utc': page['logs'][0]['timestamp']}]})
        self.assertNotIn('PRIVATE', stdout.getvalue())

    def test_cli_valid_app_only_page_is_empty_but_not_an_error(self):
        payload = {'logs': [request('/operator/login', type='app')], 'hasMore': False}
        stdout = io.StringIO()
        with patch('sys.stdin', io.StringIO(json.dumps(payload))), contextlib.redirect_stdout(stdout):
            code = main()
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(stdout.getvalue()), {'requests': []})


    def test_cli_rejects_paginated_pages_and_invalid_has_more_flags(self):
        # hasMore=true means the current page cannot prove absence in the window.
        complete = request('/webhooks/whatsapp?code=PRIVATE_OAUTH_CODE',
                           method='POST', statusCode='503')
        cases = (
            ({'logs': [], 'hasMore': True, 'nextStartTime': '2026-10-30T01:03:00Z'},
             2, {'requests': [], 'error': 'incomplete_page'}),
            ({'logs': [complete], 'hasMore': True, 'nextEndTime': '2026-10-30T01:04:00Z'},
             2, {'requests': [], 'error': 'incomplete_page'}),
            ({'logs': [complete], 'hasMore': False},
             0, {'requests': [safe_request_row(complete)]}),
            ({'logs': [], 'hasMore': 'true'},
             2, {'requests': [], 'error': 'invalid_input'}),
        )
        for body, expected_rc, expected_output in cases:
            with self.subTest(has_more=body['hasMore'], count=len(body['logs'])):
                stdout = io.StringIO()
                with patch('sys.stdin', io.StringIO(json.dumps(body))), contextlib.redirect_stdout(stdout):
                    rc = main()
                self.assertEqual(rc, expected_rc)
                self.assertEqual(json.loads(stdout.getvalue()), expected_output)
                self.assertNotIn('PRIVATE', stdout.getvalue())


    def test_network_path_authority_does_not_impersonate_a_known_route(self):
        # urlsplit('//host/path').path is '/path': without a guard, this
        # would falsely classify a network-path reference as a NEXUS route.
        for endpoint in ('/', '/webhooks/whatsapp',
                         '/operator/calendar/write/callback',
                         '/operator/pilot/supervisor/start'):
            with self.subTest(endpoint=endpoint):
                raw_path = '//example.invalid' + endpoint + '?code=PRIVATE_SYNTHETIC'
                actual = safe_request_row(request(raw_path, method='POST', statusCode='503'))
                self.assertEqual(actual['path'], '[redacted-path]')
                self.assertEqual(actual['status'], 503)
                self.assertNotIn('PRIVATE_SYNTHETIC', repr(actual))
        # Normal relative paths with query strings still report the exact safe route.
        good = safe_request_row(request('/webhooks/whatsapp?code=PRIVATE_SYNTHETIC'))
        self.assertEqual(good['path'], '/webhooks/whatsapp')
        self.assertNotIn('PRIVATE_SYNTHETIC', repr(good))
        # Exercise the offline CLI as well, with no real Render log or network.
        payload = {'logs': [request('//example.invalid/webhooks/whatsapp?secret=PRIVATE_SYNTHETIC',
                                    method='POST', statusCode='503')], 'hasMore': False}
        stdout = io.StringIO()
        with patch('sys.stdin', io.StringIO(json.dumps(payload))), contextlib.redirect_stdout(stdout):
            code = main()
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(stdout.getvalue())['requests'][0]['path'], '[redacted-path]')
        self.assertNotIn('PRIVATE_SYNTHETIC', stdout.getvalue())


    def test_control_characters_do_not_impersonate_known_routes(self):
        # urlsplit silently removes CR/LF/TAB before exact route matching.
        # Untrusted paths must not become evidence of a valid webhook/callback.
        adversarial = ('/webhooks/\nwhatsapp', '/webhooks/\twhatsapp',
                       '/webhooks/whats\rapp', '/operator/login/call\tback',
                       '/operator/login/callback\n?code=PRIVATE_SYNTHETIC',
                       '/webhooks/whatsapp\x00?token=PRIVATE_SYNTHETIC',
                       '/webhooks/whatsapp\x7f?token=PRIVATE_SYNTHETIC')
        for path in adversarial:
            with self.subTest(path=repr(path)):
                actual = safe_request_row(request(path, method='POST', statusCode='503'))
                self.assertEqual(actual['path'], '[redacted-path]')
                self.assertEqual(actual['status'], 503)
                self.assertNotIn('PRIVATE_SYNTHETIC', repr(actual))

    def test_valid_routes_and_queries_still_sanitize_after_control_fix(self):
        for path, expected in (('/webhooks/whatsapp', '/webhooks/whatsapp'),
                               ('/webhooks/whatsapp?code=PRIVATE', '/webhooks/whatsapp'),
                               ('/operator/login/callback?state=PRIVATE', '/operator/login/callback')):
            with self.subTest(path=path):
                actual = safe_request_row(request(path))
                self.assertEqual(actual['path'], expected)
                self.assertNotIn('PRIVATE', repr(actual))

    def test_cli_control_path_cannot_be_misclassified(self):
        payload = {'logs': [request('/webhooks/\nwhatsapp?code=PRIVATE_SYNTHETIC',
                                    method='POST', statusCode='503')], 'hasMore': False}
        stdout = io.StringIO()
        with patch('sys.stdin', io.StringIO(json.dumps(payload))), contextlib.redirect_stdout(stdout):
            code = main()
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(stdout.getvalue())['requests'][0]['path'], '[redacted-path]')
        self.assertNotIn('PRIVATE_SYNTHETIC', stdout.getvalue())

    def test_cli_rejects_ambiguous_duplicate_json_keys(self):
        # Python's default JSON decoder keeps the last duplicate value. That
        # can turn an incomplete Render page or nonempty page into empty/success.
        examples = (
            '{"logs":[{"labels":[]}],"logs":[]}',
            '{"logs":[],"hasMore":true,"hasMore":false}',
            '{"logs":[],"hasMore":false,"hasMore":false}',
        )
        for raw in examples:
            with self.subTest(case=raw[:40]):
                stdout = io.StringIO()
                with patch('sys.stdin', io.StringIO(raw)), contextlib.redirect_stdout(stdout):
                    code = main()
                self.assertEqual(code, 2)
                self.assertEqual(json.loads(stdout.getvalue()),
                                 {'requests': [], 'error': 'invalid_input'})


    def test_cli_does_not_claim_zero_requests_from_errored_envelope(self):
        # A response reporting an upstream error is incomplete evidence, even
        # when it also contains an empty logs list and hasMore=False.
        for key, value in (('error', 'SYNTHETIC_FAILURE'),
                           ('errors', [{'message': 'SYNTHETIC_FAILURE'}]),
                           ('error', None)):
            with self.subTest(key=key, value_type=type(value).__name__):
                envelope = {'logs': [], 'hasMore': False, key: value}
                stdout = io.StringIO()
                with patch('sys.stdin', io.StringIO(json.dumps(envelope))), \
                        contextlib.redirect_stdout(stdout):
                    code = main()
                self.assertEqual(code, 2)
                self.assertEqual(json.loads(stdout.getvalue()),
                                 {'requests': [], 'error': 'invalid_input'})
                self.assertNotIn('SYNTHETIC_FAILURE', stdout.getvalue())


if __name__ == '__main__':
    unittest.main()
