"""Synthetic WSGI output faults: no network, provider or PostgreSQL proof."""
import unittest
from datetime import timedelta
from urllib.parse import urlencode, urlsplit
from unittest.mock import Mock, patch
import test_google_oauth_backend_http as fixtures
from nexus_adaptacao import google_integration_runtime as host

class PublishedWSGIBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.f=fixtures.BackendTests();self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.env={'PATH_INFO':'/oauth/google/status','REQUEST_METHOD':'GET',
            'wsgi.url_scheme':'https','HTTP_HOST':urlsplit(fixtures.ORIGIN).netloc,
            'QUERY_STRING':'','HTTP_COOKIE':'synthetic_session=known'}
        self.env_config={k:'synthetic-not-real' for k in host._REQUIRED}
        self.env_config.update(NEXUS_GOOGLE_OAUTH_ENABLED='1',NEXUS_GOOGLE_ORIGIN=fixtures.ORIGIN)
        self.fetch=Mock(return_value=({},self.f.now+timedelta(minutes=5)))
        self.builder=Mock(return_value=(self.f.app,Mock(side_effect=AssertionError('No login'))))
        self.app=host.GoogleIntegrationRuntime(self.env_config,cert_fetch=self.fetch,builder=self.builder)
        clock=patch.object(host,'datetime').start();clock.now.side_effect=lambda zone:self.f.now
        self.addCleanup(patch.stopall)
        patch('socket.socket',side_effect=AssertionError('No network')).start()

    def broken_once(self,app,status):
        calls=[];error=BrokenPipeError('synthetic transport')
        def start(s,headers,exc_info=None):
            calls.append((s,exc_info));raise error
        with self.assertRaises(BrokenPipeError) as caught:app(self.env,start)
        self.assertIs(caught.exception,error)
        self.assertEqual([(status,None)],calls)

    def test_backend_success_output_is_not_recaught(self):
        self.broken_once(self.f.app,'200 OK')

    def test_backend_disabled_output_is_not_recaught(self):
        self.f.app.enabled=False
        self.broken_once(self.f.app,'503 Service Unavailable')

    def test_host_success_output_is_not_recaught(self):
        self.broken_once(self.app,'200 OK')
        self.fetch.assert_called_once();self.builder.assert_called_once()

    def test_host_origin_rejection_output_is_not_recaught(self):
        self.env['HTTP_HOST']='foreign.invalid'
        self.broken_once(self.app,'400 Bad Request');self.fetch.assert_not_called()

    def test_host_internal_failure_is_redacted_and_output_once(self):
        self.fetch.side_effect=RuntimeError('synthetic-private-material')
        self.broken_once(self.app,'503 Service Unavailable');self.builder.assert_not_called()

    def test_host_callback_output_failure_never_retries_exchange_or_storage(self):
        state=self.f.begin()
        self.env.update(PATH_INFO=urlsplit(fixtures.REDIRECT).path,
            QUERY_STRING=urlencode({'state':state,'code':fixtures.CODE}))
        self.broken_once(self.app,'200 OK')
        self.assertEqual(1,len(self.f.exchange_calls));self.assertEqual(1,len(self.f.vault.calls))
        self.assertEqual(403,self.f.callback(state)['status'])
        self.assertEqual(1,len(self.f.exchange_calls));self.assertEqual(1,len(self.f.vault.calls))

if __name__=='__main__':unittest.main()
