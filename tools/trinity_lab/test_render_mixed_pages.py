"""Fail-closed regression for ambiguous offline Render export envelopes.

All inputs are synthetic; this does not exercise Render or attest NEXUS M0.
"""
import contextlib
import io
import json
import unittest
from unittest.mock import patch

from render_request_evidence import main


SECRET = 'SYNTHETIC_PRIVATE_OAUTH_CODE'


def invoke(document):
    output = io.StringIO()
    with patch('sys.stdin', io.StringIO(json.dumps(document))), contextlib.redirect_stdout(output):
        status = main()
    return status, json.loads(output.getvalue()), output.getvalue()


class MixedPageEnvelopeTests(unittest.TestCase):
    def test_mixed_page_array_cannot_hide_unread_requests(self):
        # A full pages wrapper and one apparently empty single page must not
        # be interpreted as a complete zero-request Render response.
        hidden = {'hasMore': True, 'logs': [{
            'id': SECRET, 'timestamp': '2026-11-06T04:00:00Z',
            'labels': [{'name': 'type', 'value': 'request'},
                       {'name': 'method', 'value': 'POST'},
                       {'name': 'statusCode', 'value': '503'},
                       {'name': 'path', 'value': '/webhooks/whatsapp?' + SECRET}],
        }]}
        for mixed in (
            {'logs': [], 'hasMore': False, 'pages': [hidden]},
            {'logs': [], 'hasMore': False, 'pages': []},
            {'logs': [], 'hasMore': False, 'pages': None},
        ):
            with self.subTest(pages_type=type(mixed['pages']).__name__, count=len(mixed['pages'] or [])):
                status, result, raw = invoke(mixed)
                self.assertEqual(status, 2)
                self.assertEqual(result, {'requests': [], 'error': 'invalid_input'})
                self.assertNotIn(SECRET, raw)

    def test_unambiguous_single_complete_page_remains_valid(self):
        status, result, _ = invoke({'logs': [], 'hasMore': False})
        self.assertEqual(status, 0)
        self.assertEqual(result, {'requests': []})

    def test_bare_multi_page_wrapper_is_rejected_without_counts(self):
        status, result, _ = invoke({'pages': [{'logs': [], 'hasMore': False}]})
        self.assertEqual(status, 2)
        self.assertEqual(result, {'requests': [], 'error': 'invalid_input'})


if __name__ == '__main__':
    unittest.main()
