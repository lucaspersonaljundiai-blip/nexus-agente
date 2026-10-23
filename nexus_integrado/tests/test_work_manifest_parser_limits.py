"""CLI rejection of parser limits, without traceback or source disclosure."""
import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path

from trinity_acceptance import main


class ManifestParserLimitsTests(unittest.TestCase):
    def check_rejected(self, raw):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'untrusted.json'
            path.write_text(raw, encoding='utf-8')
            output, errors = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors):
                code = main([str(path)])
            self.assertEqual(code, 2)
            self.assertEqual(output.getvalue(), '')
            self.assertEqual(errors.getvalue(), 'INVALID EVIDENCE MANIFEST: unable to read valid JSON\n')
            self.assertNotIn(directory, errors.getvalue())

    def test_nested_json_returns_sanitized_error(self):
        depth = max(10_000, sys.getrecursionlimit() * 10)
        self.check_rejected('[' * depth + '0' + ']' * depth)

    def test_integer_limit_returns_sanitized_error(self):
        get_limit = getattr(sys, 'get_int_max_str_digits', None)
        if get_limit is None or get_limit() == 0:
            self.skipTest('interpreter has no enabled integer conversion limit')
        self.check_rejected('{"schema_version":' + '9' * (get_limit() + 1) + '}')
