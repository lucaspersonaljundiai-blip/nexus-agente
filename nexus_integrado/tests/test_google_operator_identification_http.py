"""Offline signed RSA HTTP; browser persistence and private intake are fixtures."""
from datetime import timedelta
from urllib.parse import parse_qs, urlsplit, urlencode
import json
import unittest
import test_google_operator_identification as fixtures
from test_google_operator_login_http import FakeBrowserStore
from nexus_adaptacao.google_operator_identification_http import (
    GoogleOperatorIdentificationHTTP, BASE, BROWSER_COOKIE, START_COOKIE, PREAUTH_COOKIE)

class IdentificationHTTPTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): fixtures.IdentificationTests.setUpClass()
    def setUp(self):
        self.f=fixtures.IdentificationTests();self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.store=FakeBrowserStore(lambda:self.f.f.now);self.candidates=[]
        self.app=self.build();self.cookie=BROWSER_COOKIE+'='+self.f.browser;self.origin=fixtures.fixtures.ORIGIN
    def accept(self,candidate):self.candidates.append(candidate);return True
    def build(self,**changes):
        args=dict(core=self.f.app,browser_store=self.store,supervisor_challenge=self.f.challenge,
            candidate_sink=self.accept,clock=lambda:self.f.f.now,enabled=True)
        args.update(changes);return GoogleOperatorIdentificationHTTP(**args)
    def environ(self,path=BASE,method='GET',query='',cookie=None,**changes):
        env={'PATH_INFO':path,'REQUEST_METHOD':method,'QUERY_STRING':query,'wsgi.url_scheme':'https',
            'HTTP_HOST':urlsplit(self.origin).netloc,'CONTENT_LENGTH':'0','HTTP_COOKIE':self.cookie if cookie is None else cookie}
        env.update(changes);return env
    def request(self,*args,**kwargs):
        result={}
        def output(status,headers):result.update(status=int(status.split()[0]),headers=headers)
        result['body']=json.loads(b''.join(self.app(self.environ(*args,**kwargs),output)))
        self.assertEqual('no-store',dict(result['headers'])['Cache-Control'])
        self.assertFalse(result['body']['operator_authenticated']);self.assertFalse(result['body']['administrator_authorized'])
        return result
    def get_cookie(self,response,name):
        return next(v.split(';')[0] for k,v in response['headers'] if k=='Set-Cookie' and v.startswith(name+'='))
    def challenge(self):
        r=self.request();self.assertEqual(200,r['status'])
        return self.cookie+'; '+self.get_cookie(r,START_COOKIE),r['body']['csrf_token']
    def start(self):
        cookie,csrf=self.challenge()
        r=self.request(BASE+'/start','POST',cookie=cookie,HTTP_ORIGIN=self.origin,HTTP_X_CSRF_TOKEN=csrf)
        self.assertEqual(303,r['status'])
        return self.cookie+'; '+self.get_cookie(r,PREAUTH_COOKIE),parse_qs(urlsplit(dict(r['headers'])['Location']).query)['state'][0]
    def callback_args(self,started):
        cookie,state=started
        return dict(path=BASE+'/callback',cookie=cookie,query=urlencode({'state':state,'code':'synthetic-code-long'}))
    def finish(self,started,**changes):
        args=self.callback_args(started);args.update(changes);return self.request(**args)
    def test_signed_chain_private_candidate_only(self):
        r=self.finish(self.start());self.assertEqual(200,r['status']);self.assertEqual(1,len(self.candidates))
        self.assertEqual(fixtures.fixtures.SUBJECT,self.candidates[0].subject)
        for secret in (fixtures.fixtures.SUBJECT,self.f.challenge,'__Host-nexus_operator_session'):
            self.assertNotIn(secret,json.dumps(r))
        self.assertEqual('awaiting_private_supervisor_review',r['body']['state'])
    def test_default_disabled_no_store_or_exchange(self):
        self.app=self.build(enabled=False);self.assertEqual(503,self.request()['status'])
        self.assertEqual({},self.store.starts);self.assertFalse(self.f.store.used)
    def test_missing_browser_no_supervisor_issuance(self):
        self.assertEqual(403,self.request(cookie='')['status']);self.assertEqual({},self.store.starts)
        self.assertFalse(self.f.store.used)
    def test_origin_and_forwarded_headers(self):
        for change in ({'wsgi.url_scheme':'http','HTTP_X_FORWARDED_PROTO':'https'},
                       {'HTTP_HOST':'evil.invalid','HTTP_X_FORWARDED_HOST':urlsplit(self.origin).netloc},
                       {'HTTP_ORIGIN':'https://evil.invalid'}):
            self.assertEqual(400,self.request(**change)['status'])
        self.assertEqual({},self.store.starts)
    def test_routes_methods_body_query(self):
        for path,method,status in ((BASE,'POST',405),(BASE+'/start','GET',405),('/operator/login','GET',404)):
            self.assertEqual(status,self.request(path,method)['status'])
        for change in ({'CONTENT_LENGTH':'1'},{'HTTP_TRANSFER_ENCODING':'chunked'}):
            self.assertEqual(400,self.request(**change)['status'])
        self.assertEqual(400,self.request(query='supervisor=attacker')['status'])
    def test_cookie_ambiguity_limits_controls(self):
        for cookie in (self.cookie+'; '+self.cookie,'x='+'x'*8192,'x=\n'):
            self.assertEqual(403,self.request(cookie=cookie)['status'])
        self.assertFalse(self.f.store.used)
    def test_start_origin_csrf_browser_binding(self):
        cookie,csrf=self.challenge()
        for changes in ({'HTTP_X_CSRF_TOKEN':'z'*43},{'HTTP_ORIGIN':None},{'cookie':cookie.replace(self.f.browser,'z'*43)}):
            args=dict(cookie=cookie,HTTP_ORIGIN=self.origin,HTTP_X_CSRF_TOKEN=csrf);args.update(changes)
            self.assertEqual(403,self.request(BASE+'/start','POST',**args)['status'])
        self.assertFalse(self.f.store.used);self.assertEqual(1,len(self.store.starts))
    def test_expired_start_no_supervisor_claim(self):
        cookie,csrf=self.challenge();self.f.f.now+=timedelta(minutes=6)
        self.assertEqual(403,self.request(BASE+'/start','POST',cookie=cookie,HTTP_ORIGIN=self.origin,HTTP_X_CSRF_TOKEN=csrf)['status'])
        self.assertFalse(self.f.store.used)
    def test_wrong_callback_browser_preserves_legitimate_state(self):
        started=self.start()
        self.assertEqual(403,self.finish(started,cookie=started[0].replace(self.f.browser,'z'*43))['status'])
        self.assertEqual([],self.f.f.exchange_calls);self.assertEqual(200,self.finish(started)['status'])
    def test_callback_replay_only_one_exchange_and_intake(self):
        started=self.start();self.assertEqual(200,self.finish(started)['status']);self.assertEqual(403,self.finish(started)['status'])
        self.assertEqual(1,len(self.f.f.exchange_calls));self.assertEqual(1,len(self.candidates))
    def test_callback_store_expiry_and_clock_rollback(self):
        for delay in (timedelta(minutes=6),timedelta(seconds=-1)):
            with self.subTest(delay=delay):
                self.setUp();started=self.start();original=self.store.load_callback
                def delayed(*args):
                    result=original(*args);self.f.f.now+=delay;return result
                self.store.load_callback=delayed
                self.assertEqual(403,self.finish(started)['status']);self.assertEqual([],self.f.f.exchange_calls)
    def test_provider_error_redacted(self):
        started=self.start();self.f.f.transport_error=True;r=self.finish(started)
        self.assertEqual(403,r['status']);self.assertNotIn('SECRET',json.dumps(r));self.assertEqual([],self.candidates)
    def test_uncertain_private_intake_no_retry(self):
        def uncertain(candidate):self.candidates.append(candidate);raise TimeoutError('SECRET')
        self.app=self.build(candidate_sink=uncertain);started=self.start();r=self.finish(started)
        self.assertEqual(403,r['status']);self.assertNotIn('SECRET',json.dumps(r))
        self.assertEqual(403,self.finish(started)['status']);self.assertEqual(1,len(self.candidates))
    def test_late_private_intake_no_success(self):
        def late(candidate):self.candidates.append(candidate);self.f.f.now+=timedelta(minutes=6);return True
        self.app=self.build(candidate_sink=late)
        self.assertEqual(403,self.finish(self.start())['status']);self.assertEqual(1,len(self.candidates))
    def test_constructor_default_closed_and_incompatible_core(self):
        self.app=GoogleOperatorIdentificationHTTP(core=self.f.app,browser_store=self.store,
            supervisor_challenge=self.f.challenge,candidate_sink=self.accept,clock=lambda:self.f.f.now)
        self.assertEqual(503,self.request()['status'])
        with self.assertRaises(ValueError):self.build(core=self.f.f.app)
        self.f.app.enabled=False
        with self.assertRaises(ValueError):self.build()
    def test_start_storage_late_ack_does_not_report_redirect(self):
        cookie,csrf=self.challenge();original=self.store.put_callback
        def late(*args):original(*args);self.f.f.now+=timedelta(minutes=6)
        self.store.put_callback=late
        self.assertEqual(403,self.request(BASE+'/start','POST',cookie=cookie,HTTP_ORIGIN=self.origin,HTTP_X_CSRF_TOKEN=csrf)['status'])
        self.assertEqual([],self.f.f.exchange_calls)
    def test_invalid_callback_query_no_exchange_or_review(self):
        started=self.start()
        self.assertEqual(403,self.finish(started,query='state=first&state=second')['status'])
        self.assertEqual([],self.f.f.exchange_calls);self.assertEqual([],self.candidates)
    def test_private_sink_requires_explicit_success(self):
        self.app=self.build(candidate_sink=lambda candidate:None)
        self.assertEqual(403,self.finish(self.start())['status'])
    def test_cookie_flags_and_no_browser_or_supervisor_cookie_issued(self):
        response=self.request();cookies=[v for k,v in response['headers'] if k=='Set-Cookie']
        self.assertEqual(1,len(cookies));self.assertTrue(cookies[0].startswith(START_COOKIE+'='))
        self.assertIn('Secure; HttpOnly; Path=/; SameSite=Strict',cookies[0]);self.assertNotIn('Domain=',cookies[0])

    def test_wsgi_output_error_propagates_once_without_retry(self):
        started=self.start();calls=[];error=BrokenPipeError('transport')
        def broken(status,headers):calls.append(status);raise error
        with self.assertRaises(BrokenPipeError) as caught:self.app(self.environ(**self.callback_args(started)),broken)
        self.assertIs(error,caught.exception);self.assertEqual(['200 OK'],calls)
        self.assertEqual(1,len(self.candidates));self.assertEqual(1,len(self.f.f.exchange_calls))

if __name__=='__main__':unittest.main()
