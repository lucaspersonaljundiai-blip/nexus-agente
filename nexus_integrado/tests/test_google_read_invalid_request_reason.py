"""Offline regression for privacy-safe Google READ 400 classification."""
import unittest
from unittest.mock import patch
from nexus_adaptacao.google_read_consent_ui import ReadConsentUI


class _OAuth:
    origin = 'https://nexus.example.test'


class ReadInvalidRequestReasonTests(unittest.TestCase):
    def setUp(self):
        self.ui = object.__new__(ReadConsentUI)
        self.ui.oauth = _OAuth()
        self.base = {
            'PATH_INFO': '/operator/calendar/read',
            'REQUEST_METHOD': 'GET',
            'wsgi.url_scheme': 'https',
            'HTTP_HOST': 'nexus.example.test',
            'QUERY_STRING': '',
            'CONTENT_LENGTH': '0',
        }

    def request(self, **overrides):
        e = dict(self.base, **overrides)
        captured = []
        with patch('nexus_adaptacao.google_read_consent_ui._AUDIT.warning') as warning:
            payload = b''.join(self.ui._handle(e, lambda status, headers: captured.append(status)))
        return captured[0], payload, warning

    def test_valid_get_returns_page_without_warning(self):
        status, body, warning = self.request()
        self.assertEqual(status, '200 OK')
        self.assertIn(b'Consentimento', body)
        warning.assert_not_called()

    def test_each_failed_guard_is_classified_without_values(self):
        cases = (
            ('scheme', {'wsgi.url_scheme': 'http'}),
            ('host', {'HTTP_HOST': 'wrong.example.test'}),
            ('origin', {'HTTP_ORIGIN': 'https://foreign.example.test'}),
            ('transfer_encoding', {'HTTP_TRANSFER_ENCODING': 'chunked'}),
            ('content_length', {'CONTENT_LENGTH': '12'}),
            ('query', {'QUERY_STRING': 'code=SENSITIVE_CODE&state=SENSITIVE_STATE'}),
        )
        for expected, changes in cases:
            with self.subTest(expected=expected):
                status, body, warning = self.request(**changes)
                self.assertEqual(status, '400 Bad Request')
                self.assertIn(b'invalid_request', body)
                warning.assert_called_once_with(
                    'NEXUS_GOOGLE_READ_INVALID_REQUEST reasons=%s', expected)
                self.assertNotIn('SENSITIVE', str(warning.call_args))
                self.assertNotIn('wrong.example.test', str(warning.call_args))
                self.assertNotIn('foreign.example.test', str(warning.call_args))

    def test_multiple_failing_guards_do_not_echo_values(self):
        status, _, warning = self.request(
            **{'wsgi.url_scheme': 'http',
               'QUERY_STRING': 'code=SECRET',
               'HTTP_HOST': 'untrusted.example.test'})
        self.assertEqual(status, '400 Bad Request')
        warning.assert_called_once_with(
            'NEXUS_GOOGLE_READ_INVALID_REQUEST reasons=%s', 'scheme,host,query')
        self.assertNotIn('SECRET', str(warning.call_args))


if __name__ == '__main__':
    unittest.main()
