"""Normal renewal bridge with existing signed offline login and fake stores."""
import json
import unittest
from datetime import timedelta
from urllib.parse import urlsplit,parse_qs,urlencode
from unittest.mock import patch
import test_google_operator_login_http as login_fixture
from test_google_operator_login import SUBJECT
from nexus_adaptacao.google_operator_login_http import START_COOKIE
from nexus_adaptacao.google_operator_login import PREAUTH_COOKIE
from nexus_adaptacao.google_oauth_operator_session import COOKIE_NAME
from nexus_adaptacao.google_operator_login_ui import NormalLoginUI,PAGE,START,SCRIPT_PATH,SCRIPT

class NormalLoginUITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): login_fixture.LoginHTTPTests.setUpClass()
    def setUp(self):
        self.f=login_fixture.LoginHTTPTests('runTest');self.f.setUp()
        self.f.app.bootstrap=None
        self.f.fixture.repo.principals[('https://accounts.google.com',SUBJECT)]=self.f.fixture.approval
        self.app=NormalLoginUI(self.f.app)
        self.origin=self.f.origin
    def call(self,path=PAGE,method='GET',**changes):
        env={'PATH_INFO':path,'REQUEST_METHOD':method,'QUERY_STRING':'','CONTENT_LENGTH':'0',
             'wsgi.url_scheme':'https','HTTP_HOST':urlsplit(self.origin).netloc,
             'HTTP_ACCEPT':'text/html',**changes}
        r={}
        r['body']=b''.join(self.app(env,lambda status,headers:r.update(status=int(status[:3]),headers=headers)))
        return r
    def cookie(self,r,name):return self.f.cookie(r,name)
    def begin(self,previous=None):
        challenge=self.call(HTTP_ACCEPT='application/json')
        csrf=json.loads(challenge['body'])['csrf_token']
        cookie=self.cookie(challenge,START_COOKIE)
        if previous:cookie+='; '+previous
        started=self.call(START,'POST',HTTP_ORIGIN=self.origin,HTTP_COOKIE=cookie,HTTP_X_CSRF_TOKEN=csrf)
        self.assertEqual(started['status'],200)
        target=urlsplit(json.loads(started['body'])['redirect'])
        self.assertEqual((target.scheme,target.netloc,target.path),('https','accounts.google.com','/o/oauth2/v2/auth'))
        self.assertEqual(parse_qs(target.query)['scope'],['openid'])
        self.assertNotIn(csrf,target.query)
        return started,parse_qs(target.query)['state'][0],(cookie,csrf)
    def complete(self,started,state,**changes):
        return self.call(PAGE+'/callback',QUERY_STRING=urlencode({'state':state,'code':'synthetic-code-long'}),
                         HTTP_COOKIE=self.cookie(started,PREAUTH_COOKIE),**changes)
    def test_page_and_script_are_inert_no_auth_grant(self):
        for path in (PAGE,SCRIPT_PATH):
            r=self.call(path);self.assertEqual(r['status'],200)
            self.assertEqual(dict(r['headers'])['Cache-Control'],'no-store')
            self.assertEqual(dict(r['headers'])['Referrer-Policy'],'no-referrer')
            self.assertIn("script-src 'self'",dict(r['headers'])['Content-Security-Policy'])
            self.assertNotIn('Set-Cookie',dict(r['headers']))
        self.assertEqual(self.f.store.starts,{})
        self.assertEqual(self.f.fixture.repo.commit_count,0)
        self.assertIn("if(busy)return;busy=true;button.disabled=true",SCRIPT)
        self.assertIn("history.replaceState(null,'','/operator/login')",SCRIPT)
        self.assertNotIn('localStorage',SCRIPT);self.assertNotIn('sessionStorage',SCRIPT)
    def test_signed_normal_login_preserves_cookies_hides_csrf(self):
        started,state,_=self.begin();r=self.complete(started,state)
        self.assertEqual(r['status'],200);self.assertIn(b'/operator/calendar/read',r['body'])
        self.assertNotIn(b'csrf_token',r['body']);self.assertNotIn(state.encode(),r['body'])
        self.assertNotIn(b'synthetic-code-long',r['body'])
        session=self.cookie(r,COOKIE_NAME)
        headers=[v for k,v in r['headers'] if k=='Set-Cookie']
        self.assertTrue(any('Secure; HttpOnly; Path=/; SameSite=Lax' in h for h in headers))
        self.assertEqual(self.f.fixture.repo.commit_count,1)
        self.assertEqual(len(self.f.fixture.repo.principals),1)
        self.assertEqual(self.f.fixture.repo.used,set())
    def test_expired_session_renewal_uses_existing_principal(self):
        started,state,_=self.begin();first=self.complete(started,state)
        old=self.cookie(first,COOKIE_NAME)
        self.f.fixture.now+=timedelta(minutes=16)
        # Browser Max-Age drops the expired cookie; do not bypass PG rotation guards.
        started,state,_=self.begin()
        with patch('google.auth._helpers.utcnow',return_value=self.f.fixture.now.replace(tzinfo=None)):
            r=self.complete(started,state)
        self.assertEqual(r['status'],200);self.assertNotEqual(old,self.cookie(r,COOKIE_NAME))
        self.assertEqual(len(self.f.fixture.repo.revoked),0)
        self.assertEqual(len(self.f.fixture.repo.principals),1)
    def test_unknown_principal_is_not_provisioned(self):
        self.f.fixture.repo.principals.clear();s,state,_=self.begin();r=self.complete(s,state)
        self.assertEqual(r['status'],403);self.assertNotIn(b'/operator/calendar/read',r['body'])
        self.assertEqual(self.f.fixture.repo.principals,{})
        self.assertEqual(self.f.fixture.repo.commit_count,0)
    def test_origin_csrf_body_query_and_method_rejected(self):
        for changes in ({'HTTP_ORIGIN':'https://foreign.invalid'},{'QUERY_STRING':'csrf=bad'},
                        {'CONTENT_LENGTH':'1'},{'wsgi.url_scheme':'http'}):
            self.assertEqual(self.call(START,'POST',**changes)['status'],400)
        self.assertEqual(self.call(START,'GET')['status'],405)
        self.assertEqual(self.call(START,'POST')['status'],403)
        self.assertEqual(self.call(START,'POST',HTTP_ORIGIN=self.origin,HTTP_X_CSRF_TOKEN='bad')['status'],403)
        self.assertEqual(self.f.fixture.repo.commit_count,0)
    def test_duplicate_start_and_callback_no_second_effect(self):
        s,state,(cookie,csrf)=self.begin()
        r=self.call(START,'POST',HTTP_ORIGIN=self.origin,HTTP_COOKIE=cookie,HTTP_X_CSRF_TOKEN=csrf)
        self.assertEqual(r['status'],403)
        self.assertEqual(self.complete(s,state)['status'],200)
        self.assertEqual(self.complete(s,state)['status'],403)
        self.assertEqual(self.f.fixture.repo.commit_count,1)
    def test_cancel_and_expired_challenge(self):
        s,state,_=self.begin()
        r=self.call(PAGE+'/callback',HTTP_COOKIE=self.cookie(s,PREAUTH_COOKIE),
                    QUERY_STRING=urlencode({'state':state,'error':'access_denied'}))
        self.assertEqual(r['status'],403);self.assertEqual(self.f.fixture.repo.commit_count,0)
        r=self.call(HTTP_ACCEPT='application/json');cookie=self.cookie(r,START_COOKIE);csrf=json.loads(r['body'])['csrf_token']
        self.f.fixture.now+=timedelta(minutes=6)
        self.assertEqual(self.call(START,'POST',HTTP_ORIGIN=self.origin,HTTP_COOKIE=cookie,HTTP_X_CSRF_TOKEN=csrf)['status'],403)
    def test_json_contract_and_bootstrap_not_wrapped(self):
        r=self.call(HTTP_ACCEPT='application/json');self.assertIn('csrf_token',json.loads(r['body']))
        self.f.app.bootstrap=self.f.fixture.approval
        with self.assertRaises(ValueError):NormalLoginUI(self.f.app)
    def test_runtime_mount_and_disabled_gate(self):
        from nexus_adaptacao import google_integration_runtime as runtime
        config={k:'fixture' for k in runtime._REQUIRED};config.update(NEXUS_GOOGLE_ORIGIN=self.origin,NEXUS_GOOGLE_OAUTH_ENABLED='1')
        app=runtime.GoogleIntegrationRuntime(config,cert_fetch=lambda now:({},now+timedelta(minutes=1)),
              builder=lambda *a,**k:(None,self.f.app))
        self.app=app
        self.assertIn(b'Entrar com Google',self.call()['body'])
        self.assertEqual(self.call(SCRIPT_PATH)['status'],200)
        config['NEXUS_GOOGLE_OAUTH_ENABLED']='0'
        self.assertEqual(self.call()['status'],503)
    def test_output_failure_not_replayed(self):
        calls=[]
        def fail(*a):calls.append(a);raise RuntimeError('output failed')
        with self.assertRaises(RuntimeError):self.app({'PATH_INFO':PAGE,'REQUEST_METHOD':'GET','HTTP_ACCEPT':'text/html',
          'wsgi.url_scheme':'https','HTTP_HOST':urlsplit(self.origin).netloc},fail)
        self.assertEqual(len(calls),1)

if __name__=='__main__':unittest.main()
