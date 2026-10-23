"""WSGI offline requests with signed Google fixtures and two explicitly fake stores."""
from datetime import timedelta
from threading import Lock
from urllib.parse import urlsplit,parse_qs,urlencode
from unittest.mock import Mock
import json
import unittest

from nexus_adaptacao.google_operator_login_http import (
    GoogleOperatorLoginHTTP,BrowserCallbackState,ConsumedStartChallenge,
    START_COOKIE,application,
)
from nexus_adaptacao.google_operator_login import PREAUTH_COOKIE
from nexus_adaptacao.google_oauth_operator_session import COOKIE_NAME


class FakeBrowserStore:
    """Lock-based fake only; no production durability or encryption claim."""
    def __init__(self,clock):
        self.clock=clock;self.lock=Lock();self.starts={};self.callbacks={}
    def put_start(self,cookie_digest,csrf_digest,expires_at,now):
        with self.lock:self.starts[cookie_digest]=(csrf_digest,expires_at)
    def consume_start(self,cookie_digest,csrf_digest,now):
        with self.lock:
            row=self.starts.get(cookie_digest)
            if row is None or row[0]!=csrf_digest:raise PermissionError()
            del self.starts[cookie_digest]
            if not now<=self.clock()<row[1]:raise PermissionError()
            return ConsumedStartChallenge(row[1])
    def put_callback(self,preauth_digest,state,now):
        with self.lock:self.callbacks[preauth_digest]=state
    def load_callback(self,preauth_digest,now):
        with self.lock:return self.callbacks.get(preauth_digest)


class LoginHTTPTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from test_google_operator_login import GoogleLoginTests
        GoogleLoginTests.setUpClass()

    def setUp(self):
        from test_google_operator_login import GoogleLoginTests,ORIGIN
        self.fixture=GoogleLoginTests(methodName='runTest');self.fixture.setUp()
        self.origin=ORIGIN
        self.store=FakeBrowserStore(clock=lambda:self.fixture.now)
        self.app=GoogleOperatorLoginHTTP(core=self.fixture.app,browser_store=self.store,
            bootstrap=self.fixture.approval,clock=lambda:self.fixture.now,enabled=True)

    def request(self,path='/operator/login',method='GET',query='',cookie=None,**changes):
        environ={'PATH_INFO':path,'REQUEST_METHOD':method,'QUERY_STRING':query,
                 'wsgi.url_scheme':'https','HTTP_HOST':urlsplit(self.origin).netloc,'CONTENT_LENGTH':'0'}
        if cookie is not None:environ['HTTP_COOKIE']=cookie
        environ.update(changes)
        result={}
        def start(status,headers):result.update(status=int(status.split()[0]),headers=headers)
        result['body']=json.loads(b''.join(self.app(environ,start)))
        self.assertEqual('no-store',dict(result['headers'])['Cache-Control'])
        self.assertEqual('no-referrer',dict(result['headers'])['Referrer-Policy'])
        return result

    def cookie(self,response,name):
        return next(v.split(';',1)[0] for k,v in response['headers']
                    if k=='Set-Cookie' and v.startswith(name+'='))

    def challenge(self):
        response=self.request();self.assertEqual(200,response['status'])
        return self.cookie(response,START_COOKIE),response['body']['csrf_token']

    def start(self,challenge=None):
        cookie,csrf=challenge or self.challenge()
        response=self.request('/operator/login/start','POST',cookie=cookie,
            HTTP_ORIGIN=self.origin,HTTP_X_CSRF_TOKEN=csrf)
        self.assertEqual(303,response['status'])
        location=dict(response['headers'])['Location']
        state=parse_qs(urlsplit(location).query)['state'][0]
        return self.cookie(response,PREAUTH_COOKIE),state

    def callback(self,started,**changes):
        cookie,state=started
        args=dict(path='/operator/login/callback',query=urlencode({'state':state,'code':'synthetic-code-long'}),cookie=cookie)
        args.update(changes)
        return self.request(**args)

    def test_full_signed_http_chain_and_cookie_flags(self):
        challenge=self.request()
        self.assertFalse(challenge['body']['operator_authenticated'])
        header=next(v for k,v in challenge['headers'] if k=='Set-Cookie')
        self.assertIn('SameSite=Strict',header);self.assertIn('Secure; HttpOnly; Path=/',header)
        started=self.start((self.cookie(challenge,START_COOKIE),challenge['body']['csrf_token']))
        response=self.callback(started)
        self.assertEqual(200,response['status']);self.assertTrue(response['body']['operator_authenticated'])
        self.assertFalse(response['body']['google_connected']);self.assertFalse(response['body']['production_ready'])
        cookies=[v for k,v in response['headers'] if k=='Set-Cookie']
        self.assertEqual(2,len(cookies));self.assertTrue(any('Max-Age=0' in v for v in cookies))
        for cookie in cookies:self.assertIn('SameSite=Lax',cookie);self.assertNotIn('Domain=',cookie)
        self.assertEqual(1,self.fixture.repo.commit_count)

    def test_default_disabled_core_and_http_no_side_effects(self):
        self.app=GoogleOperatorLoginHTTP(core=self.fixture.app,browser_store=self.store)
        self.assertEqual(503,self.request()['status'])
        self.assertEqual({},self.store.starts);self.assertEqual([],self.fixture.exchange_calls)
        self.app=application
        self.assertEqual(503,self.request()['status'])

    def test_enabled_http_requires_enabled_core(self):
        with self.assertRaises(ValueError):GoogleOperatorLoginHTTP(
            core=self.fixture.build(enabled=False),browser_store=self.store,enabled=True)

    def test_wrong_methods_and_routes(self):
        for path,method,expected in (('/operator/login','POST',405),('/operator/login/start','GET',405),
                                    ('/operator/login/callback','POST',405),('/unknown','GET',404)):
            self.assertEqual(expected,self.request(path,method)['status'])
        self.assertEqual({},self.store.starts)

    def test_fake_forwarded_https_and_host_do_not_authorize(self):
        for changes in ({'wsgi.url_scheme':'http','HTTP_X_FORWARDED_PROTO':'https'},
                        {'HTTP_HOST':'attacker.invalid','HTTP_X_FORWARDED_HOST':urlsplit(self.origin).netloc}):
            self.assertEqual(400,self.request(**changes)['status'])
        self.assertEqual({},self.store.starts)

    def test_cross_site_origin_rejected(self):
        challenge=self.challenge()
        response=self.request('/operator/login/start','POST',cookie=challenge[0],
            HTTP_ORIGIN='https://attacker.invalid',HTTP_X_CSRF_TOKEN=challenge[1])
        self.assertEqual(400,response['status']);self.assertEqual(1,len(self.store.starts))
        self.assertEqual([],self.fixture.exchange_calls)

    def test_origin_missing_on_post_rejected(self):
        cookie,csrf=self.challenge()
        self.assertEqual(403,self.request('/operator/login/start','POST',cookie=cookie,HTTP_X_CSRF_TOKEN=csrf)['status'])
        self.assertEqual(1,len(self.store.starts))

    def test_csrf_missing_wrong_foreign_browser_rejected(self):
        one,two=self.challenge(),self.challenge()
        for csrf in (None,'wrong',two[1]):
            self.assertEqual(403,self.request('/operator/login/start','POST',cookie=one[0],
                HTTP_ORIGIN=self.origin,HTTP_X_CSRF_TOKEN=csrf)['status'])
        self.assertEqual(2,len(self.store.starts));self.assertEqual({},self.fixture.repo.intents)
        self.start(one)

    def test_start_csrf_one_use(self):
        challenge=self.challenge();self.start(challenge)
        response=self.request('/operator/login/start','POST',cookie=challenge[0],
            HTTP_ORIGIN=self.origin,HTTP_X_CSRF_TOKEN=challenge[1])
        self.assertEqual(403,response['status']);self.assertEqual(1,len(self.fixture.repo.intents))

    def test_cookie_ambiguity_controls_limits(self):
        for raw in ('a=1; a=2','a=1, a=2','a="quoted"','a=1\n','a=1\x00',
                    'a=1\t','a=é','a=1;',b'a=1',1,'a='+'x'*8192):
            self.assertEqual(403,self.request(cookie=raw)['status'])
        self.assertEqual({},self.store.starts)

    def test_start_and_challenge_reject_body_query_and_transfer_encoding(self):
        for changes in ({'query':'bootstrap=attacker'},{'CONTENT_LENGTH':'1'},
                        {'HTTP_TRANSFER_ENCODING':'chunked'}):
            self.assertEqual(400,self.request(**changes)['status'])
        self.assertEqual({},self.store.starts)

    def test_callback_foreign_cookie_does_not_burn_rightful_intent(self):
        one,two=self.start(),self.start()
        response=self.callback(one,cookie=two[0])
        self.assertEqual(403,response['status']);self.assertEqual([],self.fixture.exchange_calls)
        self.assertEqual(200,self.callback(one)['status'])

    def test_callback_missing_cookie_or_query_csrf_cannot_replace_server_context(self):
        started=self.start()
        self.assertEqual(403,self.callback(started,cookie='')['status'])
        self.assertEqual(403,self.callback(started,query=urlencode({
            'state':started[1],'code':'synthetic-code-long','csrf_token':'attacker'}))['status'])
        self.assertEqual([],self.fixture.exchange_calls)
        self.assertEqual(200,self.callback(started)['status'])

    def test_callback_replay_exchanges_once(self):
        started=self.start();self.assertEqual(200,self.callback(started)['status'])
        self.assertEqual(403,self.callback(started)['status']);self.assertEqual(1,len(self.fixture.exchange_calls))

    def test_expired_start_and_callback_fail_closed(self):
        challenge=self.challenge();self.fixture.now+=timedelta(minutes=5)
        self.assertEqual(403,self.request('/operator/login/start','POST',cookie=challenge[0],
            HTTP_ORIGIN=self.origin,HTTP_X_CSRF_TOKEN=challenge[1])['status'])
        started=self.start();self.fixture.now+=timedelta(minutes=5)
        self.assertEqual(403,self.callback(started)['status']);self.assertEqual([],self.fixture.exchange_calls)

    def test_delayed_start_consume_does_not_create_core_intent(self):
        challenge=self.challenge();original=self.store.consume_start
        def delayed(*args):
            result=original(*args);self.fixture.now+=timedelta(minutes=6);return result
        self.store.consume_start=delayed
        self.assertEqual(403,self.request('/operator/login/start','POST',cookie=challenge[0],
            HTTP_ORIGIN=self.origin,HTTP_X_CSRF_TOKEN=challenge[1])['status'])
        self.assertEqual({},self.fixture.repo.intents)

    def test_delayed_callback_lookup_no_provider_exchange(self):
        started=self.start();original=self.store.load_callback
        def delayed(*args):
            result=original(*args);self.fixture.now+=timedelta(minutes=6);return result
        self.store.load_callback=delayed
        self.assertEqual(403,self.callback(started)['status']);self.assertEqual([],self.fixture.exchange_calls)

    def test_unavailable_store_does_not_echo_secret_or_redirect(self):
        self.store.put_start=Mock(side_effect=RuntimeError('RAW-SECRET-STORE'))
        response=self.request();self.assertEqual(503,response['status'])
        self.assertNotIn('RAW-SECRET',str(response));self.assertNotIn('Location',dict(response['headers']))

    def test_callback_errors_do_not_echo_query_tokens_subject(self):
        started=self.start();self.fixture.transport_error=True
        response=self.callback(started)
        self.assertEqual(403,response['status'])
        for text in ('synthetic-code-long','RAW SECRET',started[1],started[0]):self.assertNotIn(text,str(response))
        self.assertFalse(any(k=='Set-Cookie' for k,v in response['headers']))

    def test_late_core_return_withholds_cookie_after_browser_deadline(self):
        started=self.start();original=self.fixture.app.complete
        def delayed(**kwargs):
            result=original(**kwargs);self.fixture.now+=timedelta(minutes=6);return result
        self.fixture.app.complete=delayed
        response=self.callback(started)
        self.assertEqual(403,response['status'])
        self.assertFalse(any(k=='Set-Cookie' for k,v in response['headers']))
        self.assertEqual(1,self.fixture.repo.commit_count) # not claimed rollback

    def test_callback_store_failure_never_redirects_to_google(self):
        challenge=self.challenge()
        self.store.put_callback=Mock(side_effect=RuntimeError('SECRET STORE'))
        response=self.request('/operator/login/start','POST',cookie=challenge[0],
            HTTP_ORIGIN=self.origin,HTTP_X_CSRF_TOKEN=challenge[1])
        self.assertEqual(403,response['status'])
        self.assertNotIn('Location',dict(response['headers']))
        self.assertFalse(any(k=='Set-Cookie' for k,v in response['headers']))
        self.assertEqual([],self.fixture.exchange_calls)

    def test_concurrent_start_consumes_challenge_once(self):
        from concurrent.futures import ThreadPoolExecutor
        cookie,csrf=self.challenge()
        def run(_):return self.request('/operator/login/start','POST',cookie=cookie,
            HTTP_ORIGIN=self.origin,HTTP_X_CSRF_TOKEN=csrf)['status']
        with ThreadPoolExecutor(max_workers=2) as pool:statuses=list(pool.map(run,range(2)))
        self.assertEqual([303,403],sorted(statuses))
        self.assertEqual(1,len(self.fixture.repo.intents))

    def test_supervision_is_never_accepted_from_browser(self):
        cookie,csrf=self.challenge()
        response=self.request('/operator/login/start','POST',query='bootstrap=owner&sub=attacker',cookie=cookie,
            HTTP_ORIGIN=self.origin,HTTP_X_CSRF_TOKEN=csrf)
        self.assertEqual(400,response['status']);self.assertEqual({},self.fixture.repo.principals)


if __name__=='__main__':unittest.main()
