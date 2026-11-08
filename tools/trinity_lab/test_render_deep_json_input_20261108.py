"""Offline regression for deeply nested and oversized Render JSON evidence.

No network calls or real request data. These are optional QA helpers, not
proof of a NEXUS booking, Google grant or WhatsApp delivery.
"""
from __future__ import annotations

import contextlib
import io
import json
import unittest
from unittest.mock import patch

import render_request_evidence as exporter
import render_window_reconcile as reconciler

START = '2026-11-08T12:00:00Z'
END = '2026-11-08T13:00:00Z'
INVALID = {'error': 'invalid_input', 'requests': []}


def invoke(module, raw: str) -> tuple[int, dict]:
    output = io.StringIO()
    with patch('sys.stdin', io.StringIO(raw)), contextlib.redirect_stdout(output):
        code = (module.main([START, END]) if module is reconciler
                else module.main())
    return code, json.loads(output.getvalue())


class DeepAndOversizedRenderInput(unittest.TestCase):
    def assert_rejected_by_both(self, raw: str):
        for module in (exporter, reconciler):
            with self.subTest(module=module.__name__):
                self.assertEqual(invoke(module, raw), (2, INVALID))

    def test_deeply_nested_ignored_field_fails_closed(self):
        # Around 20 KB: valid JSON whose nesting exceeds normal Python
        # JSON decoder recursion limits. Do not expose tracebacks or raw data.
        extra = '[' * 10000 + '0' + ']' * 10000
        self.assert_rejected_by_both(
            '{"hasMore":false,"logs":[],"ignored":' + extra + '}')

    def test_deep_reconciler_pages_wrapper_fails_closed(self):
        extra = '[' * 10000 + '0' + ']' * 10000
        raw = ('{"pages":[{"hasMore":false,"logs":[]}],"ignored":'
               + extra + '}')
        self.assertEqual(invoke(reconciler, raw), (2, INVALID))

    def test_oversized_payload_fails_before_json_parse(self):
        # Mock only the configurable length cap, not the parsing/CLI code.
        raw = json.dumps({'hasMore': False, 'logs': [], 'ignored': 'x' * 512})
        for module in (exporter, reconciler):
            with self.subTest(module=module.__name__):
                with patch.object(module, 'MAX_INPUT_CHARS', 128):
                    self.assertEqual(invoke(module, raw), (2, INVALID))

    def test_small_valid_empty_page_is_still_accepted(self):
        raw = '{"hasMore":false,"logs":[]}'
        for module in (exporter, reconciler):
            with self.subTest(module=module.__name__):
                code, result = invoke(module, raw)
                self.assertEqual(code, 0)
                self.assertEqual(result['requests'], [])


if __name__ == '__main__':
    unittest.main(verbosity=2)
