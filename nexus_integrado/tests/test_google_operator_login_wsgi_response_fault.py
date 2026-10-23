"""Fault injection at WSGI output, not PostgreSQL/Google or real transport proof."""
import unittest
from urllib.parse import urlencode,urlsplit
from unittest.mock import patch
import test_google_operator_login_http as fixtures


class ResponseLossExperiment(unittest.TestCase):
    @classmethod
    def setUpClass(cls):fixtures.LoginHTTPTests.setUpClass()

    def setUp(self):
        self.f=fixtures.LoginHTTPTests(methodName='runTest');self.f.setUp()
        self.started=self.f.start()
        cookie,state=self.started
        self.env=dict(PATH_INFO='/operator/login/callback',REQUEST_METHOD='GET',
            QUERY_STRING=urlencode({'state':state,'code':'synthetic-code-long'}),
            HTTP_COOKIE=cookie,HTTP_HOST=urlsplit(self.f.origin).netloc,
            CONTENT_LENGTH='0',**{'wsgi.url_scheme':'https'})

    def assert_single_commit_and_replay_denied(self):
        self.assertEqual(1,self.f.fixture.repo.commit_count)
        self.assertEqual(1,len(self.f.fixture.repo.sessions))
        self.assertEqual(1,len(self.f.fixture.exchange_calls))
        self.assertEqual(403,self.f.callback(self.started)['status'])
        self.assertEqual(1,self.f.fixture.repo.commit_count)
        self.assertEqual(1,len(self.f.fixture.exchange_calls))

    def test_body_lost_after_headers_does_not_reexecute_login(self):
        statuses=[]
        def start(status,headers):statuses.append(status)
        with patch('socket.socket',side_effect=AssertionError('No real transport')):
            body=self.f.app(self.env,start)
            # Server loses connection before consuming/sending the body. There
            # is deliberately no claim that the browser did/did not get cookies.
            self.assertEqual(['200 OK'],statuses)
            self.assertTrue(body)
        self.assert_single_commit_and_replay_denied()

    def test_response_failure_preserves_single_commit_and_replay_barrier(self):
        attempts=[]
        def broken(status,headers,exc_info=None):
            attempts.append(status)
            raise BrokenPipeError('synthetic transport lost')
        with self.assertRaises(BrokenPipeError):self.f.app(self.env,broken)
        self.assertGreaterEqual(len(attempts),1)
        self.assert_single_commit_and_replay_denied()

    def test_wsgi_does_not_replace_response_without_exc_info(self):
        attempts=[]
        def server(status,headers,exc_info=None):
            attempts.append((status,exc_info is not None))
            # Model failure after server accepted the first response headers.
            # Any replacement must use exc_info or propagate the original error.
            raise BrokenPipeError('synthetic transport lost')
        with self.assertRaises(BrokenPipeError):self.f.app(self.env,server)
        self.assertEqual([('200 OK',False)],attempts)
        self.assertTrue(all(has_exc for _,has_exc in attempts[1:]),
            'Replacement responses without exc_info: '+repr(attempts))

    def test_disabled_http_output_error_propagates_once_without_login(self):
        self.f.app.enabled=False
        calls=[]
        def broken(status,headers):
            calls.append(status);raise BrokenPipeError('synthetic')
        with self.assertRaises(BrokenPipeError):self.f.app(self.env,broken)
        self.assertEqual(['503 Service Unavailable'],calls)
        self.assertEqual(0,self.f.fixture.repo.commit_count)
        self.assertEqual([],self.f.fixture.exchange_calls)

    def test_internal_error_fallback_does_not_catch_transport_error(self):
        calls=[]
        def broken(status,headers):
            calls.append(status);raise BrokenPipeError('synthetic')
        with patch.object(self.f.app,'_handle',side_effect=RuntimeError('SECRET fixture')):
            with self.assertRaises(BrokenPipeError):self.f.app(self.env,broken)
        self.assertEqual(['503 Service Unavailable'],calls)
        self.assertEqual(0,self.f.fixture.repo.commit_count)

    def test_callback_rejection_output_error_is_not_reclassified(self):
        calls=[]
        def broken(status,headers):
            calls.append(status);raise BrokenPipeError('synthetic')
        env=self.env|{'QUERY_STRING':'state=invalid&code=invalid'}
        with self.assertRaises(BrokenPipeError):self.f.app(env,broken)
        self.assertEqual(['403 Forbidden'],calls)
        self.assertEqual(0,self.f.fixture.repo.commit_count)

    def test_actual_transport_exception_identity_preserved(self):
        error=OSError('synthetic output failure')
        def broken(status,headers):raise error
        with self.assertRaises(OSError) as got:self.f.app(self.env,broken)
        self.assertIs(error,got.exception)
        self.assert_single_commit_and_replay_denied()


class RuntimeResponseLossExperiment(unittest.TestCase):
    def setUp(self):
        import test_google_operator_runtime as runtime_fixtures
        self.f=runtime_fixtures.OperatorRuntimeTests(methodName='runTest');self.f.setUp()

    def assert_one_output_attempt(self,runtime):
        calls=[];error=BrokenPipeError('synthetic runtime transport')
        def broken(status,headers):
            calls.append(status);raise error
        with self.assertRaises(BrokenPipeError) as got:
            runtime({'PATH_INFO':'/operator/login'},broken)
        self.assertIs(error,got.exception)
        self.assertEqual(['503 Service Unavailable'],calls)
        self.f.no_io()

    def test_disabled_runtime_does_not_retry_output(self):
        self.assert_one_output_attempt(self.f.build())

    def test_expired_certificate_runtime_does_not_retry_output(self):
        runtime=self.f.build(enabled=True)
        self.f.clock.return_value=self.f.verifier.certificates_valid_until
        self.assert_one_output_attempt(runtime)

    def test_clock_exception_runtime_does_not_retry_output(self):
        runtime=self.f.build(enabled=True)
        self.f.clock.side_effect=RuntimeError('SECRET clock fixture')
        self.assert_one_output_attempt(runtime)


if __name__=='__main__':unittest.main()
