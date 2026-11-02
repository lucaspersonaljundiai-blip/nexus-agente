"""Offline regression for the real consent-only WSGI handler.

Run from repository root:
python -m unittest discover -s nexus_integrado/tests -p 'test_consent_503_diagnostics.py' -v
No providers, secrets or database needed.
"""
import io
import logging
import pathlib
import sys
import unittest
from unittest.mock import patch
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from nexus_adaptacao import family_consent_only as subject


class ConsentDiagnosticsTests(unittest.TestCase):
    def invoke(self, *, path=subject.PATH, method='POST', raw=b'{}',
               query='', content_type='application/json', signature='sha256=fake',
               declared_length=None,
               parse_error=None, persist_error=None):
        environ = {'PATH_INFO': path, 'REQUEST_METHOD': method,
                   'QUERY_STRING': query, 'CONTENT_TYPE': content_type,
                   'CONTENT_LENGTH': str(len(raw) if declared_length is None else declared_length),
                   'wsgi.input': io.BytesIO(raw),
                   'HTTP_X_HUB_SIGNATURE_256': signature}
        observed = []
        def start(status, headers):
            observed.append((status, dict(headers)))
        with patch.object(subject, 'parse', side_effect=parse_error or (lambda *_: {'synthetic': True})) as parser, \
             patch.object(subject, 'persist', side_effect=persist_error or (lambda *_: None)) as writer, \
             self.assertLogs('nexus.family.consent', level=logging.WARNING) if (
                 path == subject.PATH and method == 'POST' and
                 (query or parse_error or persist_error or not raw or
                  content_type != 'application/json' or
                  (declared_length is not None and declared_length != len(raw)))) else _NullContext() as logs:
            response = b''.join(subject.application(environ, start, {}))
        return observed[0][0], response, parser.call_count, writer.call_count, (logs.output if logs else [])

    def test_request_guard(self):
        status, body, parse_calls, write_calls, logs = self.invoke(query='unsafe=1')
        self.assertTrue(status.startswith('503'))
        self.assertEqual((parse_calls, write_calls), (0, 0))
        self.assertIn('phase=request_validation', logs[0])
        self.assertNotIn(b'unsafe', body)

    def test_signature_or_window_failure(self):
        status, body, _, writes, logs = self.invoke(parse_error=PermissionError('secret-sentinel'))
        self.assertTrue(status.startswith('503'))
        self.assertEqual(writes, 0)
        self.assertIn('phase=signature_policy_or_window', logs[0])
        self.assertNotIn('secret-sentinel', logs[0])

    def test_database_failure(self):
        status, body, _, writes, logs = self.invoke(persist_error=RuntimeError('dsn-sentinel'))
        self.assertTrue(status.startswith('503'))
        self.assertEqual(writes, 1)
        self.assertIn('phase=postgres_persistence', logs[0])
        self.assertNotIn('dsn-sentinel', logs[0])
        self.assertIn(b'consent_not_acknowledged', body)

    def test_success(self):
        status, body, _, writes, logs = self.invoke()
        self.assertTrue(status.startswith('200'))
        self.assertEqual(writes, 1)
        self.assertFalse(logs)
        self.assertIn(b'consent_intake_recorded', body)

    def test_wrong_path(self):
        status, _, calls, writes, logs = self.invoke(path='/unrelated')
        self.assertTrue(status.startswith('404'))
        self.assertEqual((calls, writes), (0, 0))
        self.assertFalse(logs)

    def test_wrong_method(self):
        status, _, calls, writes, logs = self.invoke(method='GET')
        self.assertTrue(status.startswith('405'))
        self.assertEqual((calls, writes), (0, 0))
        self.assertFalse(logs)

    def test_truncated_body(self):
        status, _, calls, writes, logs = self.invoke(raw=b'{}', declared_length=3)
        self.assertTrue(status.startswith('503'))
        self.assertEqual((calls, writes), (0, 0))
        self.assertIn('phase=request_validation', logs[0])


class _NullContext:
    def __enter__(self):
        return None
    def __exit__(self, *_):
        return False


if __name__ == '__main__':
    unittest.main()
