"""Synthetic offline contract: malformed critical labels must not imply zero requests.

Runs independently against the two existing Trinity CLIs; no Render/network access.
"""
from __future__ import annotations

import contextlib
import io
import json
import unittest
from unittest.mock import patch

from render_request_evidence import main as exporter_main
from render_window_reconcile import main as reconciler_main

START, END = '2026-11-07T10:00:00Z', '2026-11-07T10:10:00Z'
SECRET = 'SYNTHETIC_SECRET_NEVER_OUTPUT'


def row(kind='app', extras=()):
    labels = [{'name': 'type', 'value': kind}]
    if kind == 'request':
        labels.extend(({'name': 'method', 'value': 'POST'},
                       {'name': 'path', 'value': '/webhooks/whatsapp?code=' + SECRET},
                       {'name': 'statusCode', 'value': '200'}))
    labels.extend(extras)
    return {'id': 'SYNTHETIC_ID', 'timestamp': '2026-11-07T10:01:00Z',
            'labels': labels, 'message': SECRET}


def invoke(fn, entry, reconciler=False):
    output = io.StringIO()
    payload = json.dumps({'logs': [entry], 'hasMore': False})
    with patch('sys.stdin', io.StringIO(payload)), contextlib.redirect_stdout(output):
        rc = fn([START, END]) if reconciler else fn()
    return rc, json.loads(output.getvalue()), output.getvalue()


class NonRequestCriticalLabels(unittest.TestCase):
    def assert_case(self, entry, expected_code, expected_path=None):
        for kind, fn, is_reconciler in (('exporter', exporter_main, False),
                                        ('reconciler', reconciler_main, True)):
            with self.subTest(kind=kind):
                code, answer, raw_output = invoke(fn, entry, is_reconciler)
                self.assertEqual(code, expected_code)
                self.assertNotIn(SECRET, raw_output)
                self.assertNotIn('SYNTHETIC_ID', raw_output)
                if expected_code == 2:
                    self.assertEqual(answer, {'error': 'invalid_input', 'requests': []})
                else:
                    self.assertEqual(len(answer['requests']), 1 if expected_path else 0)
                    if expected_path:
                        self.assertEqual(answer['requests'][0]['path'], expected_path)

    def test_nonrequest_null_critical_values_fail_closed(self):
        for name, value in (('method', None), ('statusCode', False), ('path', [])):
            with self.subTest(name=name):
                self.assert_case(row(extras=[{'name': name, 'value': value}]), 2)

    def test_nonrequest_duplicate_critical_labels_fail_closed(self):
        for key in ('type', 'method', 'path', 'statusCode'):
            with self.subTest(key=key):
                if key == 'type':
                    labels = [{'name': 'type', 'value': 'app'},
                              {'name': 'type', 'value': 'app'}]
                    entry = row()
                    entry['labels'] = labels
                else:
                    entry = row(extras=[{'name': key, 'value': 'x'},
                                        {'name': key, 'value': 'y'}])
                self.assert_case(entry, 2)

    def test_valid_nonrequest_extra_critical_label_still_ignored(self):
        self.assert_case(row(extras=[{'name': 'statusCode', 'value': '200'},
                                     {'name': 'unknownExtra', 'value': SECRET}]), 0)

    def test_valid_request_and_private_query_still_safe(self):
        self.assert_case(row(kind='request'), 0, '/webhooks/whatsapp')


if __name__ == '__main__':
    unittest.main(verbosity=2)
