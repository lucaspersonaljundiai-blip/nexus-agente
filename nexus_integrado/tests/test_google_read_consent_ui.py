"""Read UI boundary and actual offline OAuth backend; no real network."""
import json
import unittest
from unittest.mock import patch
from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace
from urllib.parse import parse_qs,urlsplit,urlencode
from tests import test_google_oauth_backend_http as fixture
ORIGIN, REDIRECT = fixture.ORIGIN, fixture.REDIRECT
from nexus_adaptacao.google_read_consent_ui import ReadConsentUI, PAGE

class ReadConsentTests(unittest.TestCase):
    resolve=fixture.BackendTests.resolve
    verify=fixture.BackendTests.verify
    build=fixture.BackendTests.build
    call=fixture.BackendTests.call
    def setUp(self):
        fixture.BackendTests.setUp(self)
        # Existing backend's legacy fixture is used for exchange mechanics; the
        # bridge's exact allowlist and identity-profile gate are explicit here.
        self.app.identity_profile_enabled=True
        self.app.identity_verifier=SimpleNamespace(allowlist=frozenset({(self.ctx.operator_id,self.ctx.clinic_id,self.ctx.calendar_id,self.ctx.expected_google_account)}))
        self.ui=ReadConsentUI(self.app)

    def ui_call(self,path=PAGE+'/session',method='POST',**changes):
        env={'PATH_INFO':path,'REQUEST_METHOD':method,'QUERY_STRING':'',
            'wsgi.url_scheme':'https','HTTP_HOST':urlsplit(ORIGIN).netloc,'HTTP_ORIGIN':ORIGIN,
            'HTTP_COOKIE':'synthetic_session=known','CONTENT_LENGTH':'0',
            'HTTP_X_NEXUS_READ_UI':'1','HTTP_X_CSRF_TOKEN':self.ctx.csrf_token} | changes
        response={}
        body=b''.join(self.ui(env,lambda status,headers:response.update(status=int(status[:3]),headers=dict(headers))))
        response['body']=body
        return response

    def test_consent_only_hides_manual_read_and_keeps_session_and_start(self):
        self.ui=ReadConsentUI(self.app, manual_read_check=False)
        page=self.ui_call(PAGE,'GET')
        self.assertEqual(page['status'],200)
        self.assertNotIn(b'id="read-check"',page['body'])
        self.assertIn(b'id="read-consent"',page['body'])
        self.assertEqual(self.ui_call(PAGE+'/check')['status'],404)
        self.assertEqual(self.ui_call()['status'],200)
        started=self.ui_call(PAGE+'/start')
        self.assertEqual(started['status'],200)
        self.assertEqual(urlsplit(json.loads(started['body'])['redirect']).hostname,'accounts.google.com')

    def test_ui_happy_session_start_and_google_target(self):
        page=self.ui_call(PAGE,'GET');self.assertEqual(page['status'],200)
        self.assertIn(b'nao comprova',page['body'].replace('ã'.encode(),b'a'))
        s=self.ui_call();self.assertEqual(s['status'],200)
        csrf=json.loads(s['body'])['csrf_token'];self.assertEqual(csrf,self.ctx.csrf_token)
        r=self.ui_call(PAGE+'/start',HTTP_X_CSRF_TOKEN=csrf);self.assertEqual(r['status'],200)
        target=urlsplit(json.loads(r['body'])['redirect'])
        self.assertEqual((target.scheme,target.netloc,target.path),('https','accounts.google.com','/o/oauth2/v2/auth'))
        self.assertEqual(parse_qs(target.query)['redirect_uri'],[REDIRECT])
        self.assertEqual(r['headers']['Cache-Control'],'no-store')

    def test_missing_expired_or_foreign_binding_session(self):
        self.assertEqual(self.ui_call(HTTP_COOKIE='')['status'],401)
        original=self.ctx
        for changed in (replace(original,expires_at=self.now),replace(original,operator_id='other'),
                        replace(original,clinic_id='other'),replace(original,calendar_id='other'),
                        replace(original,expected_google_account='other')):
            self.ctx=changed;self.assertEqual(self.ui_call()['status'],401)
        self.ctx=original

    def test_csrf_and_origin_rejected(self):
        self.assertEqual(self.ui_call(HTTP_ORIGIN='https://foreign.invalid')['status'],400)
        self.assertEqual(self.ui_call(HTTP_ORIGIN=None)['status'],403)
        self.assertEqual(self.ui_call(HTTP_X_NEXUS_READ_UI='')['status'],403)
        self.assertEqual(self.ui_call(PAGE+'/start',HTTP_X_CSRF_TOKEN='incorrect')['status'],403)
        self.assertEqual(self.ui_call(PAGE+'/start',QUERY_STRING='x=1')['status'],400)

    def test_cancellation_uses_existing_callback_and_does_not_store(self):
        r=self.ui_call(PAGE+'/start');state=parse_qs(urlsplit(json.loads(r['body'])['redirect']).query)['state'][0]
        # Restore fixture's legacy profile because the bridge is the unit under
        # test and this fixture's fake exchange uses the legacy scope.
        self.app.identity_profile_enabled=False
        outcome=self.call(urlsplit(REDIRECT).path,'GET',urlencode({'state':state,'error':'access_denied'}))
        self.assertIn(outcome['status'],(403,))
        self.assertFalse(outcome['body'].get('google_connected',False));self.assertEqual(self.vault.calls,[])

    def test_mount_and_oauth_gate(self):
        from nexus_adaptacao import google_integration_runtime as runtime
        from nexus_adaptacao.meta_webhook_application import application as host
        env={'PATH_INFO':PAGE,'REQUEST_METHOD':'GET','QUERY_STRING':'',
             'wsgi.url_scheme':'https','HTTP_HOST':urlsplit(ORIGIN).netloc,'CONTENT_LENGTH':'0'}
        calls=[]
        def call():
            response={};raw=b''.join(host(env,lambda status,headers:response.update(status=int(status[:3]))))
            return response['status'],raw
        disabled=runtime.GoogleIntegrationRuntime({})
        with patch.object(runtime,'application',disabled):
            self.assertEqual(call()[0],503)
        config={name:'fixture' for name in runtime._REQUIRED}
        config['NEXUS_GOOGLE_OAUTH_ENABLED']='1';config['NEXUS_GOOGLE_ORIGIN']=ORIGIN
        app=runtime.GoogleIntegrationRuntime(config,
            cert_fetch=lambda now: ({},now+timedelta(minutes=1)),
            builder=lambda *args,**kwargs: (self.app,None))
        with patch.object(runtime,'application',app):
            status,body=call()
        self.assertEqual(status,200);self.assertIn(b'/operator/calendar/read/script',body)

    def test_csrf_is_for_the_authenticated_session_and_revocation_is_rechecked(self):
        from hashlib import sha256
        from nexus_adaptacao.google_oauth_operator_session import GoogleOAuthOperatorSessionResolver,AuthenticatedOperatorSession,COOKIE_NAME
        token1='a'*43;token2='b'*43
        context1=self.ctx
        context2=replace(self.ctx,session_id='t'*48,csrf_token='d'*48)
        records={sha256(b'nexus-operator-session-v1\x00'+token1.encode()).digest():AuthenticatedOperatorSession(context1,self.now-timedelta(seconds=1),False,True),
                 sha256(b'nexus-operator-session-v1\x00'+token2.encode()).digest():AuthenticatedOperatorSession(context2,self.now-timedelta(seconds=1),False,True)}
        self.app.resolve_operator=GoogleOAuthOperatorSessionResolver(origin=ORIGIN,load_session_by_digest=records.get,clock=lambda:self.now)
        one=self.ui_call(HTTP_COOKIE=COOKIE_NAME+'='+token1)
        two=self.ui_call(HTTP_COOKIE=COOKIE_NAME+'='+token2)
        self.assertEqual(json.loads(one['body'])['csrf_token'],context1.csrf_token)
        self.assertEqual(json.loads(two['body'])['csrf_token'],context2.csrf_token)
        wrong=self.ui_call(PAGE+'/start',HTTP_COOKIE=COOKIE_NAME+'='+token2,HTTP_X_CSRF_TOKEN=context1.csrf_token)
        self.assertEqual(wrong['status'],403)
        digest=sha256(b'nexus-operator-session-v1\x00'+token2.encode()).digest()
        records[digest]=replace(records[digest],revoked=True)
        revoked=self.ui_call(HTTP_COOKIE=COOKIE_NAME+'='+token2)
        self.assertEqual(revoked['status'],401);self.assertNotIn(b'csrf_token',revoked['body'])
        self.assertEqual(self.ui_call(HTTP_COOKIE=COOKIE_NAME+'='+token1,HTTP_ORIGIN='https://foreign.invalid')['status'],400)

    def test_binding_change_rebuilds_cached_backend_before_releasing_csrf(self):
        from nexus_adaptacao import google_integration_runtime as runtime
        config={name:'fixture' for name in runtime._REQUIRED}
        config['NEXUS_GOOGLE_OAUTH_ENABLED']='1';config['NEXUS_GOOGLE_ORIGIN']=ORIGIN
        calls=[]
        original=self.app.identity_verifier.allowlist
        def builder(env,**kwargs):
            calls.append(env['NEXUS_GOOGLE_BINDINGS_JSON'])
            self.app.identity_verifier.allowlist = original if env['NEXUS_GOOGLE_BINDINGS_JSON']=='fixture' else frozenset()
            return self.app,None
        app=runtime.GoogleIntegrationRuntime(config,cert_fetch=lambda now: ({},now+timedelta(minutes=1)),builder=builder)
        env={'PATH_INFO':PAGE+'/session','REQUEST_METHOD':'POST','QUERY_STRING':'',
            'wsgi.url_scheme':'https','HTTP_HOST':urlsplit(ORIGIN).netloc,'HTTP_ORIGIN':ORIGIN,
            'HTTP_COOKIE':'synthetic_session=known','CONTENT_LENGTH':'0','HTTP_X_NEXUS_READ_UI':'1'}
        def call():
            result={};body=b''.join(app(env,lambda st,h:result.update(status=int(st[:3]))))
            return result['status'],body
        self.assertEqual(call()[0],200)
        config['NEXUS_GOOGLE_BINDINGS_JSON']='revoked'
        status,body=call();self.assertEqual(status,401);self.assertNotIn(b'csrf_token',body)
        self.assertEqual(calls,['fixture','revoked'])

    def test_mutation_during_backend_build_rejects_without_stale_cache(self):
        from nexus_adaptacao import google_integration_runtime as runtime
        config={name:'fixture' for name in runtime._REQUIRED}
        config['NEXUS_GOOGLE_OAUTH_ENABLED']='1';config['NEXUS_GOOGLE_ORIGIN']=ORIGIN
        def builder(env,**kwargs):
            env['NEXUS_GOOGLE_BINDINGS_JSON']='changed'
            return self.app,None
        app=runtime.GoogleIntegrationRuntime(config,cert_fetch=lambda now: ({},now+timedelta(minutes=1)),builder=builder)
        result={};env={'PATH_INFO':PAGE,'REQUEST_METHOD':'GET','QUERY_STRING':'',
            'wsgi.url_scheme':'https','HTTP_HOST':urlsplit(ORIGIN).netloc,'CONTENT_LENGTH':'0'}
        body=b''.join(app(env,lambda st,h:result.update(status=int(st[:3]))))
        self.assertEqual(result['status'],503);self.assertIsNone(app._apps)
        self.assertNotIn(b'csrf_token',body)

    def test_browser_callback_messages_never_claim_connection_or_echo_data(self):
        class Backend:
            enabled=True
            identity_profile_enabled=True
            identity_verifier=object()
            def __init__(self,status,payload): self.status,self.payload=status,payload
            def __call__(self,e,start):
                start(self.status,[])
                return [json.dumps(self.payload).encode()]
        for status,payload,phrase in (
            ('200 OK',{'token_storage_acknowledged':True,'account_binding_verified':True,'secret':'fixture-secret'},'Armazenamento da credencial reconhecido'),
            ('403 Forbidden',{'error':'fixture-secret'},'Consentimento não concluído')):
            with self.subTest(status=status):
                response={};ui=ReadConsentUI(Backend(status,payload))
                body=b''.join(ui.callback({},lambda st,h:response.update(status=st,headers=dict(h))))
                self.assertIn(phrase.encode(),body)
                self.assertNotIn(b'fixture-secret',body)
                self.assertIn(b'/operator/calendar/read/script',body)
                self.assertEqual(response['status'],status)
                self.assertEqual(response['headers']['Cache-Control'],'no-store')

    def test_no_response_retry_on_output_failure(self):
        calls=[]
        def broken(status,headers):calls.append(status);raise BrokenPipeError()
        env={'PATH_INFO':PAGE,'REQUEST_METHOD':'GET','QUERY_STRING':'','wsgi.url_scheme':'https','HTTP_HOST':urlsplit(ORIGIN).netloc,'CONTENT_LENGTH':'0'}
        with self.assertRaises(BrokenPipeError):self.ui(env,broken)
        self.assertEqual(len(calls),1)

class SignedReadBridgeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import test_google_oauth_identity_http as signed
        cls.fixture_type=signed.IdentityHTTPTests
        cls.fixture_type.setUpClass()

    def test_signed_identity_callback_and_replay_offline(self):
        f=self.fixture_type('runTest');f.setUp();self.addCleanup(f.doCleanups)
        ui=ReadConsentUI(f.f.app)
        env={'PATH_INFO':PAGE+'/session','REQUEST_METHOD':'POST','QUERY_STRING':'',
            'wsgi.url_scheme':'https','HTTP_HOST':urlsplit(ORIGIN).netloc,'HTTP_ORIGIN':ORIGIN,
            'HTTP_COOKIE':'synthetic_session=known','CONTENT_LENGTH':'0','HTTP_X_NEXUS_READ_UI':'1'}
        def invoke(e):
            result={};raw=b''.join(ui(e,lambda status,headers:result.update(status=int(status[:3]))))
            return result['status'],json.loads(raw)
        with patch('socket.socket',side_effect=AssertionError('Network forbidden')):
            status,proof=invoke(env);self.assertEqual(status,200)
            status,data=invoke(env|{'PATH_INFO':PAGE+'/start','HTTP_X_CSRF_TOKEN':proof['csrf_token']})
            self.assertEqual(status,200)
            state=parse_qs(urlsplit(data['redirect']).query)['state'][0]
            callback=env|{'PATH_INFO':urlsplit(REDIRECT).path,'REQUEST_METHOD':'GET',
                'QUERY_STRING':urlencode({'state':state,'code':'synthetic-code-1234567890'})}
            responses=[]
            with patch('google.auth._helpers.utcnow',side_effect=lambda:f.f.now.replace(tzinfo=None)):
                html=b''.join(ui.callback(callback,lambda status,headers:responses.append(status)))
                replay=b''.join(ui.callback(callback,lambda status,headers:responses.append(status)))
        self.assertEqual(responses,['200 OK','403 Forbidden'])
        self.assertIn('Armazenamento da credencial reconhecido'.encode(),html)
        self.assertIn('Consentimento não concluído'.encode(),replay)
        self.assertEqual(len(f.f.vault.calls),1)

if __name__=='__main__':unittest.main()
