"""Trinity QA: synthetic multi-page Render evidence safety regressions.

No Render calls, OAuth credentials, patient records or network side effects.
"""
import io
import json
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

import render_window_reconcile as tool

START = '2026-11-03T20:14:00Z'
END = '2026-11-03T21:15:00Z'


def row(identity, stamp, path='/webhooks/whatsapp?oauth=SYNTHETIC_SECRET'):
    return {'id': identity, 'timestamp': stamp,
            'labels': [{'name': 'type', 'value': 'request'},
                       {'name': 'method', 'value': 'POST'},
                       {'name': 'statusCode', 'value': '503'},
                       {'name': 'path', 'value': path}],
            'message': 'SYNTHETIC_PRIVATE_ID'}


def page(*rows, more=False):
    return {'hasMore': more, 'logs': list(rows)}


class PaginatedWindowTests(unittest.TestCase):
    def test_complete_paginated_window_preserves_observed_rows_only(self):
        first = row('id-1', '2026-11-03T20:19:44.559623923Z')
        second = row('id-2', '2026-11-03T21:04:02.754448077Z')
        result = tool.reconcile([page(first, more=True), page(second)], START, END)
        self.assertEqual(result['unique_requests_in_window'], 2)
        self.assertEqual(result['coverage'], 'not_attested_by_log_cursor')
        self.assertFalse(result['m0_proven'])
        self.assertNotIn('SYNTHETIC_SECRET', repr(result))
        self.assertNotIn('id-1', repr(result))

    def test_single_incomplete_page_is_rejected(self):
        with self.assertRaisesRegex(ValueError, 'incomplete_or_invalid_page'):
            tool.reconcile([page(more=True)], START, END)

    def test_missing_terminal_page_is_rejected(self):
        with self.assertRaisesRegex(ValueError, 'incomplete_or_invalid_page'):
            tool.reconcile([page(row('id-1', '2026-11-03T20:19:44Z'), more=True),
                            page(more=True)], START, END)

    def test_premature_terminal_page_rejected(self):
        # A first page with hasMore=False ends pagination. Additional pages
        # cannot form a coherent Render response, even if all rows are valid.
        first = row('id-1', '2026-11-03T20:19:44Z')
        second = row('id-2', '2026-11-03T20:20:44Z')
        with self.assertRaisesRegex(ValueError, 'incomplete_or_invalid_page'):
            tool.reconcile([page(first), page(second)], START, END)

    def test_cli_rejects_premature_terminal_without_leaking(self):
        payload = json.dumps({'pages': [
            page(row('secret-first', '2026-11-03T20:19:44Z')),
            page(row('secret-second', '2026-11-03T20:20:44Z'))]})
        out = io.StringIO()
        with patch('sys.stdin', io.StringIO(payload)), redirect_stdout(out):
            rc = tool.main([START, END])
        self.assertEqual(rc, 2)
        self.assertEqual(json.loads(out.getvalue()), {'error': 'invalid_input', 'requests': []})
        for hidden in ('SYNTHETIC_SECRET', 'secret-first', 'secret-second'):
            self.assertNotIn(hidden, out.getvalue())

    def test_overlap_is_deduplicated_across_pages(self):
        same = row('id-1', '2026-11-03T20:19:44Z')
        result = tool.reconcile([page(same, more=True), page(same)], START, END)
        self.assertEqual((result['unique_requests_in_window'],
                          result['duplicates_discarded']), (1, 1))

    def test_cli_complete_pages_do_not_leak_secrets(self):
        payload = json.dumps({'pages': [
            page(row('id-1', '2026-11-03T20:19:44Z'), more=True),
            page(row('id-2', '2026-11-03T20:20:44Z'))]})
        out = io.StringIO()
        with patch('sys.stdin', io.StringIO(payload)), redirect_stdout(out):
            rc = tool.main([START, END])
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out.getvalue())['unique_requests_in_window'], 2)
        self.assertNotIn('SYNTHETIC_SECRET', out.getvalue())


if __name__ == '__main__':
    unittest.main()
