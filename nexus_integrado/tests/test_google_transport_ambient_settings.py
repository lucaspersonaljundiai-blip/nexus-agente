"""No network: real stdlib clients and an explicit fake official-Flow interface.

The Flow test validates our wrapper contract, not installed requests/oauthlib.
"""
from contextlib import contextmanager, redirect_stdout
import hashlib
import http.client
import io
import logging
import os
from pathlib import Path
import socket
import ssl
import sys
import tempfile
import types
import unittest
from unittest.mock import Mock, patch
import urllib.request

from nexus_adaptacao import google_readonly, google_integration_runtime
from nexus_adaptacao import google_calendar_write_transport as direct
from nexus_adaptacao import google_calendar_process_transport as process
from tests import test_google_calendar_write_transport as fixture


class AmbientReadAndFlowTests(unittest.TestCase):
    def test_readonly_ignores_proxy_debug_and_keylog_without_weakening_tls(self):
        original = urllib.request.build_opener
        seen = []
        class Response:
            status = 200
            def __enter__(self): return self
            def __exit__(self, *_): pass
            def read(self, *_): return b'{"items":[]}'
        def build(*handlers):
            opener = original(*handlers)
            seen.extend(opener.handlers)
            opener.open = lambda *_args, **_kw: Response()
            return opener
        with tempfile.TemporaryDirectory() as directory:
            keylog = Path(directory) / 'synthetic-keylog'
            with patch.dict(os.environ, {'SSLKEYLOGFILE': str(keylog)}, clear=True), \
                    patch('urllib.request.getproxies', return_value={
                        'https': 'http://synthetic-proxy.invalid:8080'}) as proxies, \
                    patch.object(http.client.HTTPSConnection, 'debuglevel', 1), \
                    patch.object(google_readonly, 'build_opener', side_effect=build), \
                    patch.object(socket, 'socket', side_effect=AssertionError('Network forbidden')):
                result = google_readonly._http_get_json(
                    'https://www.googleapis.com/calendar/v3/calendars/synthetic/events',
                    {'Authorization': 'Bearer SYNTHETIC-NOT-A-CREDENTIAL'})
            self.assertEqual(result, {'items': []})
            proxies.assert_not_called()
            self.assertFalse(keylog.exists())
        handler = next(h for h in seen if isinstance(h, urllib.request.HTTPSHandler))
        self.assertEqual(handler._debuglevel, 0)
        self.assertEqual(handler._context.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(handler._context.check_hostname)
        self.assertIsNone(handler._context.keylog_filename)
        self.assertFalse(any(isinstance(h, urllib.request.ProxyHandler) and h.proxies
                             for h in seen))

    def test_official_flow_wrapper_disables_environment_and_forces_verified_no_redirect_fetch(self):
        session = types.SimpleNamespace(trust_env=True, verify=False,
                                        proxies={'https': 'http://synthetic.invalid'})
        fetch = Mock(return_value={'synthetic': True})
        flow = types.SimpleNamespace(oauth2session=session, fetch_token=fetch)
        factory = Mock(return_value=flow)
        module = types.ModuleType('google_auth_oauthlib.flow')
        module.Flow = types.SimpleNamespace(from_client_config=factory)
        package = types.ModuleType('google_auth_oauthlib')
        package.flow = module
        with patch.dict(sys.modules, {'google_auth_oauthlib': package,
                                     'google_auth_oauthlib.flow': module}):
            result = google_integration_runtime.bounded_flow({'synthetic': True}, scopes=('readonly',))
        self.assertIs(result, flow)
        self.assertFalse(session.trust_env)
        self.assertIs(session.verify, True)
        self.assertEqual(session.proxies, {})
        result.fetch_token(code='SYNTHETIC', timeout=999, allow_redirects=True,
                           verify=False, proxies={'https': 'http://synthetic.invalid'})
        fetch.assert_called_once_with(code='SYNTHETIC', timeout=10, allow_redirects=False,
                                      verify=True, proxies={})

    def test_unsafe_diagnostics_block_construction_and_later_fetch(self):
        @contextmanager
        def level(name, value):
            logger = logging.getLogger(name)
            previous = logger.level
            logger.setLevel(value)
            try:
                yield
            finally:
                logger.setLevel(previous)

        with tempfile.TemporaryDirectory() as directory:
            keylog = Path(directory) / 'synthetic-keylog'
            hazards = [
                lambda: patch.dict(os.environ, {'SSLKEYLOGFILE': str(keylog)}),
                lambda: patch.object(http.client.HTTPConnection, 'debuglevel', 1),
                lambda: patch.object(http.client.HTTPSConnection, 'debuglevel', 1),
                lambda: level('oauthlib', logging.DEBUG),
                lambda: level('requests_oauthlib', logging.DEBUG),
                lambda: level('google_auth_oauthlib', logging.DEBUG),
                lambda: level('requests_oauthlib.oauth2_session', logging.DEBUG),
                lambda: level('oauthlib.synthetic.child', logging.DEBUG),
                lambda: level('', logging.DEBUG),
            ]
            for index, hazard in enumerate(hazards):
                with self.subTest(hazard=index):
                    fetch = Mock()
                    flow = types.SimpleNamespace(oauth2session=types.SimpleNamespace(),
                                                 fetch_token=fetch)
                    factory = Mock(return_value=flow)
                    module = types.ModuleType('google_auth_oauthlib.flow')
                    module.Flow = types.SimpleNamespace(from_client_config=factory)
                    with patch.dict(sys.modules, {'google_auth_oauthlib.flow': module}), \
                            patch.dict(os.environ, {'SSLKEYLOGFILE': ''}), \
                            level('', logging.WARNING):
                        with hazard(), self.assertRaisesRegex(ValueError,
                                '^OAuth diagnostics configuration unavailable$'):
                            google_integration_runtime.bounded_flow({'synthetic': True})
                        factory.assert_not_called()
                        result = google_integration_runtime.bounded_flow({'synthetic': True})
                        factory.assert_called_once()
                        with hazard(), self.assertRaisesRegex(ValueError,
                                '^OAuth diagnostics configuration unavailable$'):
                            result.fetch_token(code='SYNTHETIC')
                        fetch.assert_not_called()
                        result.fetch_token(code='SYNTHETIC')
                        fetch.assert_called_once_with(code='SYNTHETIC', timeout=10,
                            allow_redirects=False, verify=True, proxies={})
                    self.assertFalse(keylog.exists())

    def test_worker_and_parent_pins_match_changed_transport(self):
        path = Path(direct.__file__).parent
        worker = (path / '_google_calendar_create_worker.py').read_text()
        self.assertIn(hashlib.sha256(Path(direct.__file__).read_bytes()).hexdigest(), worker)
        self.assertEqual(hashlib.sha256(process._HELPER.read_bytes()).hexdigest(),
                         process._HELPER_SHA256)


@unittest.skipUnless(os.environ.get('NEXUS_CREATE_DEPENDENCY_FIXTURE'),
                     'Explicit pinned PR64 fixture required')
class AmbientCreateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture.TransportTests.setUpClass()
        cls.writer = fixture.TransportTests.w
    @classmethod
    def tearDownClass(cls):
        fixture.TransportTests.tearDownClass()

    def test_direct_transport_resets_global_debug_before_connect_and_request(self):
        class FakeSocket:
            def settimeout(self, _): pass
            def sendall(self, _): pass
            def close(self): pass
        levels = []
        connection = http.client.HTTPSConnection('www.googleapis.com',
            context=ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT))
        connection.debuglevel = 1
        def connect():
            levels.append(connection.debuglevel)
            connection.sock = FakeSocket()
        connection.connect = connect
        connection.getresponse = lambda: fixture.FakeResponse()
        token = 'SYNTHETIC-NOT-A-CREDENTIAL-' + 'x' * 20
        request = self.writer.HttpRequest('GET', fixture.BASE + '/' + 'a' * 64,
            {'Authorization': 'Bearer ' + token, 'Accept': 'application/json'})
        output = io.StringIO()
        with patch.object(direct.http.client, 'HTTPSConnection', return_value=connection), \
                patch.object(socket, 'socket', side_effect=AssertionError('Network forbidden')), \
                redirect_stdout(output):
            result = direct.GoogleCalendarCreateTransport(
                allowed_calendar_id=fixture.CALENDAR, enabled=True)(request)
        self.assertEqual(result.status, 200)
        self.assertEqual(levels, [0])
        self.assertEqual(output.getvalue(), '')
