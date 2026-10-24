"""Offline WSGI/real session resolver and JS-engine fixtures; zero live I/O."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
import subprocess
import unittest
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlencode, urlsplit
from nexus_adaptacao.google_calendar_handoff import CalendarHandoff, PAGE, ROUTES, SCRIPT
from nexus_adaptacao.google_oauth_operator_session import AuthenticatedOperatorSession, GoogleOAuthOperatorSessionResolver, COOKIE_NAME
from nexus_adaptacao.google_integration_runtime import GoogleIntegrationRuntime, _REQUIRED
import test_google_oauth_backend_http as backend_fixture
from test_google_oauth_backend_http import ORIGIN, NOW, CODE, ACCESS, REFRESH, SECRET

class HandoffTests(unittest.TestCase):
    def setUp(self):
        self.f=backend_fixture.BackendTests();self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.record=AuthenticatedOperatorSession(self.f.ctx,NOW,False,True)
        self.load=Mock(side_effect=lambda _:self.record)
        self.resolver=GoogleOAuthOperatorSessionResolver(origin=ORIGIN,load_session_by_digest=self.load,clock=lambda:self.f.now)
        self.backend=self.f.build(resolve_operator=self.resolver)
        self.app=CalendarHandoff(self.backend)
        self.cookie=COOKIE_NAME+'='+'a'*43
    def call(self,path=PAGE,method='GET',query='',**changes):
        e={'PATH_INFO':path,'REQUEST_METHOD':method,'QUERY_STRING':query,
           'wsgi.url_scheme':'https','HTTP_HOST':urlsplit(ORIGIN).netloc,
           'HTTP_ORIGIN':ORIGIN,'HTTP_COOKIE':self.cookie,'CONTENT_LENGTH':'0','HTTP_ACCEPT':'text/html',
           'HTTP_X_NEXUS_CALENDAR_UI':'1','HTTP_X_CSRF_TOKEN':self.f.ctx.csrf_token}
        e.update(changes);out={}
        body=b''.join(self.app(e,lambda s,h:out.update(status=int(s[:3]),headers=h)))
        out['raw']=body;out['body']=json.loads(body) if dict(out['headers']).get('Content-Type','').startswith('application/json') else None
        self.assertEqual('no-store',dict(out['headers'])['Cache-Control'])
        self.assertFalse(any(k.lower().startswith('access-control') for k,v in out['headers']))
        for secret in (CODE,ACCESS,REFRESH,SECRET,self.cookie,self.f.ctx.session_id,self.f.ctx.expected_google_account):self.assertNotIn(secret.encode(),body)
        return out
    def begin(self):
        proof=self.call(PAGE+'/session','POST');self.assertEqual(200,proof['status'])
        self.assertEqual({'csrf_token':self.f.ctx.csrf_token},proof['body'])
        response=self.call(PAGE+'/start','POST',HTTP_X_CSRF_TOKEN=proof['body']['csrf_token']);self.assertEqual(200,response['status'])
        q=parse_qs(urlsplit(response['body']['redirect']).query)
        self.assertEqual([ORIGIN+'/oauth/google/callback'],q['redirect_uri'])
        return q['state'][0]
    def test_complete_and_replayed_callback_authoritative_no_connection_claim(self):
        state=self.begin();query=urlencode({'state':state,'code':CODE})
        result=self.call('/oauth/google/callback',query=query)
        self.assertEqual(200,result['status']);self.assertIn('armazenamento reconhecido'.encode(),result['raw'])
        self.assertNotIn(self.f.ctx.csrf_token.encode(),result['raw'])
        self.assertEqual(403,self.call('/oauth/google/callback',query=query)['status'])
        self.assertEqual(1,len(self.f.exchange_calls));self.assertEqual(1,len(self.f.vault.calls))
    def test_session_proof_strict_origin_non_simple_header_and_cookie(self):
        for changes in ({'HTTP_ORIGIN':None},{'HTTP_ORIGIN':'https://evil.invalid'},
                        {'HTTP_X_NEXUS_CALENDAR_UI':None},{'HTTP_COOKIE':''},
                        {'HTTP_HOST':'evil.invalid'},{'wsgi.url_scheme':'http'},
                        {'HTTP_COOKIE':self.cookie+'; '+self.cookie}):
            self.assertGreaterEqual(self.call(PAGE+'/session','POST',**changes)['status'],400)
        self.assertEqual(405,self.call(PAGE+'/session')['status'])
        self.assertEqual(405,self.call(PAGE+'/session','OPTIONS')['status'])
        self.assertEqual(400,self.call(PAGE+'/session','POST',query='csrf=attacker')['status'])
        self.assertEqual(400,self.call(PAGE+'/session','POST',CONTENT_LENGTH='1')['status'])
        self.assertEqual(400,self.call(PAGE+'/session','POST',HTTP_TRANSFER_ENCODING='chunked')['status'])
        self.assertEqual([],self.f.factory_calls)
    def test_revoked_expired_missing_authority_and_binding_do_not_release_csrf(self):
        for record in (None,replace(self.record,revoked=True),replace(self.record,google_link_authorized=False),
                       replace(self.record,context=replace(self.f.ctx,expires_at=NOW)),
                       replace(self.record,context=replace(self.f.ctx,calendar_id='unbound'))):
            self.record=record
            r=self.call(PAGE+'/session','POST');self.assertEqual(401,r['status']);self.assertNotIn(self.f.ctx.csrf_token.encode(),r['raw'])
    def test_revocation_between_proof_and_start_rechecked(self):
        self.assertEqual(200,self.call(PAGE+'/session','POST')['status']);self.record=replace(self.record,revoked=True)
        self.assertEqual(401,self.call(PAGE+'/start','POST')['status']);self.assertEqual([],self.f.factory_calls)
    def test_wrong_csrf_and_origin_do_not_create_intent(self):
        self.assertEqual(403,self.call(PAGE+'/start','POST',HTTP_X_CSRF_TOKEN='wrong')['status'])
        self.assertEqual(403,self.call(PAGE+'/start','POST',HTTP_ORIGIN=None)['status'])
        self.assertEqual({},self.f.store._items)
    def test_denied_expired_and_storage_unknown_preserve_error_status(self):
        state=self.begin()
        r=self.call('/oauth/google/callback',query=urlencode({'state':state,'error':'access_denied'}))
        self.assertEqual(403,r['status']);self.assertNotIn('armazenamento reconhecido'.encode(),r['raw']);self.assertEqual([],self.f.exchange_calls)
        state=self.begin();self.f.now=NOW+timedelta(hours=1)
        self.assertEqual(401,self.call('/oauth/google/callback',query=urlencode({'state':state,'code':CODE}))['status'])
        self.f.now=NOW;state=self.begin();self.f.vault.error=True
        r=self.call('/oauth/google/callback',query=urlencode({'state':state,'code':CODE}))
        self.assertEqual(503,r['status']);self.assertIn('reconciliação privada'.encode(),r['raw'])
        self.assertEqual(409,self.call(PAGE+'/start','POST')['status']);self.assertEqual(1,len(self.f.exchange_calls))
    def test_pages_reload_are_inert_and_never_disclose_csrf(self):
        for path in (PAGE,PAGE,PAGE+'/script'):
            r=self.call(path);self.assertEqual(200,r['status']);self.assertNotIn(self.f.ctx.csrf_token.encode(),r['raw'])
        self.load.assert_not_called();self.assertEqual([],self.f.factory_calls)
    def test_disabled_and_missing_bindings_never_fetch_certificates(self):
        env={name:'fixture' for name in _REQUIRED};env['NEXUS_GOOGLE_ORIGIN']=ORIGIN
        fetch=Mock(side_effect=AssertionError('network forbidden'))
        self.app=GoogleIntegrationRuntime(env,cert_fetch=fetch)
        for path in ROUTES:self.assertEqual(503,self.call(path,ROUTES[path])['status'])
        env['NEXUS_GOOGLE_OAUTH_ENABLED']='1';del env['NEXUS_GOOGLE_BINDINGS_JSON']
        self.assertEqual(503,self.call(PAGE)['status']);fetch.assert_not_called()
    def test_runtime_dispatches_handoff_and_callback_not_operator_login(self):
        env={name:'fixture' for name in _REQUIRED};env.update(NEXUS_GOOGLE_ORIGIN=ORIGIN,NEXUS_GOOGLE_OAUTH_ENABLED='1')
        runtime=GoogleIntegrationRuntime(env,cert_fetch=Mock(side_effect=AssertionError()))
        runtime._apps=(self.backend,Mock(side_effect=AssertionError('wrong route')))
        runtime._expires=datetime.now(timezone.utc)+timedelta(hours=1);self.app=runtime
        self.assertEqual(200,self.call(PAGE)['status']);state=self.begin()
        self.assertEqual(200,self.call('/oauth/google/callback',query=urlencode({'state':state,'code':CODE}))['status'])
    def test_host_new_routes_dispatch_without_startup_hooks(self):
        from test_identification_host_routing import boundary
        from nexus_adaptacao import google_integration_runtime as runtime
        host=boundary()
        for path,method in ROUTES.items():
            env={'PATH_INFO':path,'REQUEST_METHOD':method};output=Mock();sentinel=[b'fixture']
            forwarded=Mock(return_value=sentinel)
            with patch.object(runtime,'application',forwarded):
                self.assertIs(sentinel,host(env,output))
            forwarded.assert_called_once_with(env,output)
    def test_callback_spoof_success_rejected_and_cookie_status_preserved(self):
        from nexus_adaptacao.google_oauth_backend_http import GoogleOAuthBackend
        def fake(payload,status='200 OK'):
            def app(_,e,start):
                start(status,[('Set-Cookie','fixture=deleted; Max-Age=0')])
                return [json.dumps(payload).encode()]
            return app
        with patch.object(GoogleOAuthBackend,'__call__',fake({'google_connected':True})):
            self.assertEqual(503,self.call('/oauth/google/callback')['status'])
        with patch.object(GoogleOAuthBackend,'__call__',fake({'error':'callback_rejected'},'403 Forbidden')):
            r=self.call('/oauth/google/callback')
            self.assertEqual(403,r['status']);self.assertIn(('Set-Cookie','fixture=deleted; Max-Age=0'),r['headers'])
    def test_wsgi_output_failure_does_not_retry_backend(self):
        env={'PATH_INFO':PAGE,'REQUEST_METHOD':'GET','wsgi.url_scheme':'https','HTTP_HOST':urlsplit(ORIGIN).netloc}
        output=Mock(side_effect=BrokenPipeError('fixture'))
        with self.assertRaises(BrokenPipeError):self.app(env,output)
        output.assert_called_once();self.load.assert_not_called()
    def test_exception_is_sanitized(self):
        self.load.side_effect=RuntimeError(SECRET+ACCESS)
        self.assertEqual(401,self.call(PAGE+'/session','POST')['status'])
    def test_javascript_double_click_back_reload_failure_and_callback_cleanup(self):
        harness=r'''
const vm=require('vm'),assert=require('assert');const script=SCRIPT;
async function exercise(fail=false){
const button={disabled:false},out={},listeners={},calls=[],nav=[];
let unblock;const gate=new Promise(r=>unblock=r);
const context={URL,document:{getElementById:id=>id==='completed'?null:id==='consent'?button:out},
window:{addEventListener:(n,f)=>listeners[n]=f,location:{assign:x=>nav.push(x)}},
fetch:async(url,opts)=>{calls.push([url,opts]);if(calls.length===1)await gate;return {ok:!fail,json:async()=>url.endsWith('/session')?{csrf_token:'proof'}:{redirect:'https://accounts.google.com/o/oauth2/auth'}};}};
vm.runInNewContext(script,context);let a=button.onclick(),b=button.onclick();assert.equal(calls.length,1);unblock();await Promise.all([a,b]);
assert.equal(calls.length,fail?1:2);assert.equal(nav.length,fail?0:1);assert.equal(button.disabled,true);
await button.onclick();assert.equal(calls.length,fail?1:2);
listeners.pageshow();assert.equal(button.disabled,false);await button.onclick();assert.equal(calls.length,fail?2:4);
assert(calls.every(([url,o])=>o.credentials==='same-origin'&&o.method==='POST'&&o.redirect==='error'));
}
(async()=>{await exercise();await exercise(true);let history=[];
vm.runInNewContext(script,{document:{getElementById:()=>true},history:{replaceState:(...a)=>history.push(a)}});
assert.equal(history[0][2],'/operator/calendar');})().catch(e=>{console.error(e);process.exit(1)});
'''.replace('SCRIPT',json.dumps(SCRIPT))
        result=subprocess.run(['node','-e',harness],capture_output=True,text=True,timeout=10)
        self.assertEqual(0,result.returncode,result.stderr)

if __name__=='__main__':unittest.main()
