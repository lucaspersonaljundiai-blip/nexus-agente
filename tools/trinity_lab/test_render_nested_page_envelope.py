"""Fail-closed tests: nested Render pagination must not yield false zero requests.

Synthetic offline-only evidence. Does not exercise Render, Meta or NEXUS M0.
"""
import contextlib
import io
import json
import unittest
from unittest.mock import patch

import render_window_reconcile as tool

START = '2026-11-06T06:00:00Z'
END = '2026-11-06T07:00:00Z'
SENTINEL = 'SYNTHETIC_PRIVATE_NESTED_PAGE'


def hidden_request():
    return {
        'id': SENTINEL,
        'timestamp': '2026-11-06T06:10:00Z',
        'labels': [
            {'name': 'type', 'value': 'request'},
            {'name': 'method', 'value': 'POST'},
            {'name': 'statusCode', 'value': '503'},
            {'name': 'path', 'value': '/webhooks/whatsapp?code=' + SENTINEL},
        ],
    }


class NestedPageEnvelopeTests(unittest.TestCase):
    def test_inner_pages_cannot_hide_requests_or_masquerade_as_zero(self):
        for extra in ([], None, [{'hasMore': False, 'logs': [hidden_request()]}]):
            with self.subTest(extra_type=type(extra).__name__):
                suspicious = {'hasMore': False, 'logs': [], 'pages': extra}
                with self.assertRaisesRegex(ValueError, 'incomplete_or_invalid_page'):
                    tool.reconcile([suspicious], START, END)

    def test_cli_rejects_nested_wrapper_without_echoing_private_data(self):
        payload = {'pages': [{
            'hasMore': False,
            'logs': [],
            'pages': [{'hasMore': False, 'logs': [hidden_request()]}],
        }]}
        output = io.StringIO()
        with patch('sys.stdin', io.StringIO(json.dumps(payload))), contextlib.redirect_stdout(output):
            status = tool.main([START, END])
        self.assertEqual(status, 2)
        self.assertEqual(json.loads(output.getvalue()),
                         {'error': 'invalid_input', 'requests': []})
        self.assertNotIn(SENTINEL, output.getvalue())

    def test_ordinary_complete_page_still_reports_zero(self):
        result = tool.reconcile([{'hasMore': False, 'logs': []}], START, END)
        self.assertEqual(result['unique_requests_in_window'], 0)
        self.assertEqual(result['requests'], [])
        self.assertFalse(result['m0_proven'])


if __name__ == '__main__':
    unittest.main()
