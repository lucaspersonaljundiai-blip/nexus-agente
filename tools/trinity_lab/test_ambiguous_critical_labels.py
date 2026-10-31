"""Synthetic regression suite for invalid critical labels in Trinity evidence exports."""
import contextlib
import io
import json
import unittest
from unittest.mock import patch
from render_request_evidence import main, safe_request_row


CORE = [
    {'name': 'type', 'value': 'request'},
    {'name': 'method', 'value': 'POST'},
    {'name': 'statusCode', 'value': '503'},
    {'name': 'path', 'value': '/webhooks/whatsapp?code=SYNTHETIC_SECRET'},
]


def row(labels=None):
    return {'timestamp': '2026-10-30T22:09:25Z', 'labels': labels if labels is not None else [dict(x) for x in CORE],
            'message': 'SYNTHETIC_SECRET'}


def invoke_cli(payload):
    out = io.StringIO()
    with patch('sys.stdin', io.StringIO(json.dumps(payload))), contextlib.redirect_stdout(out):
        rc = main()
    return rc, json.loads(out.getvalue()), out.getvalue()


class CriticalLabelValidationTests(unittest.TestCase):
    def test_all_critical_labels_invalid_first_rejected(self):
        # Old behavior silently ignored a malformed first occurrence, then accepted
        # a second string as authoritative, misrepresenting a possibly bad HTTP status.
        for name in ('type', 'method', 'statusCode', 'path'):
            for bad_value in (None, False, 503, {'secret': 'SYNTHETIC_SECRET'}):
                with self.subTest(name=name, bad_value=type(bad_value).__name__):
                    overridden = [{'name': name, 'value': bad_value}] + [dict(x) for x in CORE]
                    self.assertIsNone(safe_request_row(row(overridden)))

    def test_invalid_single_critical_label_rejected(self):
        for name in ('type', 'method', 'statusCode', 'path'):
            with self.subTest(name=name):
                altered = [dict(x, value=None) if x['name'] == name else dict(x) for x in CORE]
                self.assertIsNone(safe_request_row(row(altered)))

    def test_valid_request_still_redacts_query_and_private_metadata(self):
        found = safe_request_row(row())
        self.assertEqual(found, {'timestamp_utc': '2026-10-30T22:09:25Z',
                                 'method':'POST', 'path':'/webhooks/whatsapp', 'status':503})
        self.assertNotIn('SYNTHETIC_SECRET', repr(found))

    def test_cli_all_invalid_first_labels_yield_error_without_leak(self):
        for name in ('type', 'method', 'statusCode', 'path'):
            with self.subTest(name=name):
                duplicated = row([{'name':name, 'value':{'secret':'SYNTHETIC_SECRET'}}] + [dict(x) for x in CORE])
                rc, parsed, output = invoke_cli({'hasMore':False, 'logs':[duplicated]})
                self.assertEqual(rc, 2)
                self.assertEqual(parsed, {'requests':[], 'error':'invalid_input'})
                self.assertNotIn('SYNTHETIC_SECRET', output)

    def test_cli_valid_app_log_is_intentionally_skipped(self):
        app = row([{'name':'type','value':'app'}])
        self.assertEqual(invoke_cli({'hasMore': False, 'logs':[app]})[:2], (0, {'requests':[]}))

    def test_cli_rejects_missing_pagination_flag_without_leak(self):
        # A Render object with no hasMore cannot establish a complete period.
        for rows in ([], [row()], [row([{'name': 'type', 'value': 'app'}])]):
            with self.subTest(row_count=len(rows)):
                rc, parsed, output = invoke_cli({'logs': rows})
                self.assertEqual(rc, 2)
                self.assertEqual(parsed, {'requests': [], 'error': 'invalid_input'})
                self.assertNotIn('SYNTHETIC_SECRET', output)

    def test_cli_rejects_incomplete_page_without_leak(self):
        rc,parsed,out=invoke_cli({'hasMore':True,'logs':[row()]})
        self.assertEqual((rc,parsed),(2, {'error':'incomplete_page','requests':[]}))
        self.assertNotIn('SYNTHETIC_SECRET',out)


if __name__ == '__main__':
    unittest.main()
