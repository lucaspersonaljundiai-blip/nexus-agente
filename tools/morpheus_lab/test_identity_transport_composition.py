"""PR142 helper + original urllib opener; HTTPS I/O is simulated, never live.

Run from repository root:
python -B -m unittest discover -s tools/morpheus_lab -p test_identity_transport_composition.py -v
"""
from contextlib import ExitStack
from email.message import Message
import io
import json
import socket
import unittest
from unittest.mock import Mock, patch
import urllib.request
import urllib.response

from analyst.operational import identity_preflight as preflight


class RecordingBody(io.BytesIO):
    def __init__(self, data):
        super().__init__(data)
        self.read_sizes = []

    def read(self, size=-1):
        self.read_sizes.append(size)
        return super().read(size)


class IdentityTransportComposition(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        # If the interception stops working, fail instead of contacting a host.
        for target in ('socket.create_connection', 'socket.socket.connect', 'socket.getaddrinfo'):
            self.stack.enter_context(patch(target, side_effect=AssertionError('network forbidden')))
        self.calls = []
        self.bodies = []
        self.auth = Mock(return_value='Bearer PUBLIC-FIXTURE')

    def response(self, code, data, *, location=None):
        def respond(handler, request):
            self.calls.append(request)
            headers = Message()
            if location:
                headers['Location'] = location
            body = RecordingBody(data)
            self.bodies.append(body)
            result = urllib.response.addinfourl(body, headers, request.full_url, code)
            result.msg = 'PUBLIC-FIXTURE'
            return result
        return self.stack.enter_context(patch.object(
            urllib.request.HTTPSHandler, 'https_open', autospec=True, side_effect=respond))

    def invoke(self, **changes):
        args = dict(enabled=True, authorization_header=self.auth,
                    expected_login='fixture-user', expected_id=42)
        args.update(changes)
        return preflight.run_once(**args)

    def test_real_opener_preserves_fixed_request_and_minimal_result(self):
        self.response(200, b'{"login":"fixture-user","id":42,"email":"OMIT-ME"}')
        self.assertEqual(self.invoke(), dict(status='verified', http_status=200,
            account_matches=True, login='fixture-user', id=42))
        self.auth.assert_called_once_with()
        self.assertEqual(len(self.calls), 1)
        request = self.calls[0]
        self.assertEqual(request.full_url, 'https://api.github.com/user')
        self.assertEqual(request.get_method(), 'GET')
        self.assertIsNone(request.data)
        self.assertEqual(request.get_header('Authorization'), 'Bearer PUBLIC-FIXTURE')
        self.assertEqual(request.timeout, 5)
        self.assertEqual(self.bodies[0].read_sizes, [8193])
        self.assertTrue(self.bodies[0].closed)

    def test_redirect_chain_never_reissues_request_even_for_same_origin(self):
        for code in (301, 302, 303, 307, 308):
            for destination in ('https://api.github.com/other', 'https://untrusted.invalid/user'):
                with self.subTest(code=code, destination=destination):
                    self.calls.clear()
                    self.auth.reset_mock()
                    with patch.object(urllib.request.HTTPSHandler, 'https_open', autospec=True,
                                      side_effect=self._redirect(code, destination)):
                        result = self.invoke()
                    self.assertEqual(result, dict(status='unverified', http_status=code,
                                                  account_matches=False))
                    self.assertEqual(len(self.calls), 1)
                    self.auth.assert_called_once_with()
                    self.assertTrue(self.bodies[-1].closed)
                    self.assertEqual(self.bodies[-1].read_sizes, [])

    def _redirect(self, code, destination):
        def respond(handler, request):
            self.calls.append(request)
            headers = Message()
            headers['Location'] = destination
            body = RecordingBody(b'OMIT-REDIRECT-BODY')
            self.bodies.append(body)
            result = urllib.response.addinfourl(body, headers, request.full_url, code)
            result.msg = 'OMIT-REDIRECT-REASON'
            return result
        return respond

    def test_transport_read_is_bounded_and_oversize_identity_is_rejected(self):
        self.response(200, b'{"login":"fixture-user","id":42,"padding":"' + b'x' * 20000 + b'"}')
        self.assertEqual(self.invoke(), dict(status='unverified', http_status=200, account_matches=False))
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.bodies[0].read_sizes, [8193])
        self.assertTrue(self.bodies[0].closed)

    def test_invalid_capability_never_reaches_https_handler(self):
        handler = self.response(200, b'{"login":"fixture-user","id":42}')
        for invalid in ('Bearer PUBLIC\r\nInjected: VALUE', 'Bearer ' + 'x' * 4001, None):
            with self.subTest(kind=type(invalid).__name__):
                self.auth.return_value = invalid
                result = self.invoke()
                self.assertEqual(result, dict(status='unverified', http_status=None, account_matches=False))
        handler.assert_not_called()
        self.assertEqual(self.calls, [])

    def test_http_error_body_and_reason_are_not_read_or_reported(self):
        self.response(401, b'OMIT-PROFILE-AND-HEADER-DATA')
        result = self.invoke()
        self.assertEqual(result, dict(status='unverified', http_status=401, account_matches=False))
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.bodies[0].read_sizes, [])
        self.assertTrue(self.bodies[0].closed)
        self.assertNotIn('OMIT', json.dumps(result))


if __name__ == '__main__':
    unittest.main()
