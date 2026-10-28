"""Offline WSGI/JS/factory checks, signed synthetic JWT + fake DBAPI only."""
import base64
from dataclasses import replace
from datetime import timedelta
import json
import subprocess
import unittest
from unittest.mock import Mock,patch
from urllib.parse import parse_qs,urlsplit,urlencode
import test_google_write_enrollment as fixture
from nexus_adaptacao.google_oauth_official_exchange import GoogleWebClientSecret
from nexus_adaptacao.google_operator_login_pg import PostgresOperatorLoginStore
from nexus_adaptacao.google_oauth_write_intents_pg import PostgresWriteOAuthIntentStore
from nexus_adaptacao.google_oauth_write_vault_pg import PostgresWriteCredentialVault
from nexus_adaptacao.google_write_policy_pg import PostgresWritePolicyRepository
from nexus_adaptacao.google_write_enrollment import GoogleWriteEnrollment
from nexus_adaptacao.google_write_enrollment_http import GoogleWriteEnrollmentHTTP,PAGE,CALLBACK,SCRIPT,WRITE_ENROLLMENT_ROUTES
from nexus_adaptacao.google_write_enrollment_runtime import build_write_enrollment_application


@unittest.skipUnless(fixture.exchange_fixture.signed.HAS_GOOGLE_AUTH,'Official google-auth required')
class WriteHTTPTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):fixture.EnrollmentTests.setUpClass()
    def setUp(self):
        self.f=fixture.EnrollmentTests();self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.f.e.client=GoogleWebClientSecret(self.f.e.client.client_id,self.f.e.client.client_secret,
            'https://nexus.example.invalid'+CALLBACK)
        c=self.f.e.ctx;self.binding=(c.operator_id,c.clinic_id,c.calendar_id,c.expected_google_account)
        self.core=GoogleWriteEnrollment(resolve_operator=self.f.resolver,policy_repository=self.f.policy,
            intent_store=self.f.intents,credential_vault=self.f.vault,client=self.f.e.client,
            identity_verifier=self.f.e.verifier,flow_factory=self.f.flow,clock=self.f.clock,
            scope=self.f.scope,enrollment_reference=self.f.reference,expected_binding=self.binding,enabled=True)
        self.app=GoogleWriteEnrollmentHTTP(origin='https://nexus.example.invalid',resolve_operator=self.f.resolver,
            cores={self.binding:self.core},enabled=True)
    def call(self,path=PAGE,method='GET',query='',**changes):
        env=self.f.env|{'PATH_INFO':path,'REQUEST_METHOD':method,'QUERY_STRING':query,
            'HTTP_ACCEPT':'application/json','HTTP_X_NEXUS_WRITE_UI':'1'}|changes
        out={};body=b''.join(self.app(env,lambda status,headers:out.update(status=int(status[:3]),headers=dict(headers))))
        out['raw']=body;out['body']=json.loads(body) if out['headers']['Content-Type'].startswith('application/json') else None
        self.assertEqual('no-store',out['headers']['Cache-Control'])
        for secret in (self.f.e.access,self.f.e.refresh,self.f.e.client.client_secret,self.f.reference):
            self.assertNotIn(secret.encode(),body)
        return out
    def begin(self):
        proof=self.call(PAGE+'/session','POST');self.assertEqual(200,proof['status'])
        self.assertEqual({'csrf_token':self.f.e.ctx.csrf_token},proof['body'])
        result=self.call(PAGE+'/start','POST');self.assertEqual(200,result['status'])
        self.f.params=parse_qs(urlsplit(result['body']['redirect']).query)
        self.assertEqual(['https://nexus.example.invalid'+CALLBACK],self.f.params['redirect_uri'])
        return self.f.params['state'][0]
    def complete(self,state,**changes):
        return self.call(CALLBACK,query=urlencode({'state':state,'code':self.f.e.code}),**changes)
    def test_pages_and_script_inert_then_explicit_flow_ack_only(self):
        for path in (PAGE,PAGE+'/script'):
            self.assertEqual(200,self.call(path)['status'])
        self.f.sessions.assert_not_called();self.assertEqual([],self.f.idb.calls);self.f.flow.assert_not_called()
        state=self.begin();result=self.complete(state)
        self.assertEqual(200,result['status'])
        self.assertEqual({'storage_acknowledged':True,'reconciliation_required':False,
            'create_authorized':False,'calendar_writes':0},result['body'])
        self.assertNotIn(state.encode(),result['raw'])
        self.assertEqual(503,self.complete(state)['status']);self.assertEqual(1,len(self.f.fetches))
    def test_strict_origin_csrf_session_mapping_body_and_query(self):
        for change in ({'HTTP_ORIGIN':None},{'HTTP_X_NEXUS_WRITE_UI':None},{'HTTP_COOKIE':''},
                       {'HTTP_HOST':'evil.invalid'},{'CONTENT_LENGTH':'1'},{'HTTP_TRANSFER_ENCODING':'chunked'}):
            self.assertGreaterEqual(self.call(PAGE+'/session','POST',**change)['status'],400)
        self.assertGreaterEqual(self.call(PAGE+'/start','POST',HTTP_X_CSRF_TOKEN='wrong')['status'],400)
        self.assertEqual(400,self.call(PAGE+'/start','POST',query='clinic=foreign')['status'])
        self.f.record=replace(self.f.record,context=replace(self.f.e.ctx,clinic_id='foreign'))
        self.assertEqual(401,self.call(PAGE+'/session','POST')['status'])
        self.assertEqual({},self.f.idb.rows);self.assertEqual([],self.f.fetches)
    def test_session_change_after_dispatch_cannot_switch_configured_binding(self):
        changed=replace(self.f.record,context=replace(self.f.e.ctx,operator_id='foreign'))
        self.f.sessions.side_effect=[self.f.record,changed]
        self.assertEqual(403,self.call(PAGE+'/session','POST')['status'])
        self.assertEqual({},self.f.idb.rows);self.assertEqual([],self.f.fetches)
        self.assertEqual([],self.f.pdb.calls)

    def test_readonly_or_create_policy_never_enrolls_and_callback_html_redacts(self):
        self.f.flags=(True,True,True,False,False);self.f.seal()
        self.assertEqual(403,self.call(PAGE+'/session','POST')['status'])
        self.f.flags=(True,True,False,False,False);self.f.seal();state=self.begin()
        result=self.complete(state,HTTP_ACCEPT='text/html')
        self.assertEqual(200,result['status']);self.assertIn(b'write-completed',result['raw'])
        self.assertNotIn(state.encode(),result['raw']);self.assertNotIn(self.f.data['credential_ref'].encode(),result['raw'])
    def test_disabled_and_wsgi_disconnect_never_replay(self):
        self.app=GoogleWriteEnrollmentHTTP(origin='https://nexus.example.invalid',resolve_operator=self.f.resolver,
            cores={self.binding:self.core},enabled=False)
        self.assertEqual(503,self.call()['status']);self.f.sessions.assert_not_called()
        env=self.f.env|{'PATH_INFO':PAGE,'REQUEST_METHOD':'GET'}
        output=Mock(side_effect=BrokenPipeError())
        with self.assertRaises(BrokenPipeError):self.app(env,output)
        output.assert_called_once();self.f.flow.assert_not_called()
    def config(self):
        c=self.f.e.ctx
        return {'NEXUS_GOOGLE_WRITE_ENROLLMENT_ENABLED':'1','NEXUS_GOOGLE_ORIGIN':'https://nexus.example.invalid',
            'NEXUS_GOOGLE_CLIENT_ID':self.f.e.client.client_id,'NEXUS_GOOGLE_CLIENT_SECRET':self.f.e.client.client_secret,
            'NEXUS_GOOGLE_ENCRYPTION_KEY_B64':base64.b64encode(b'e'*32).decode(),
            'NEXUS_GOOGLE_INDEX_KEY_B64':base64.b64encode(b'i'*32).decode(),
            'NEXUS_META_POSTGRES_DSN':'postgresql://synthetic.invalid/unreachable',
            'NEXUS_GOOGLE_WRITE_ENROLLMENTS_JSON':json.dumps([dict(operator_id=c.operator_id,clinic_id=c.clinic_id,
                calendar_id=c.calendar_id,google_account=c.expected_google_account,professional_id='professional',
                unit_id='unit',enrollment_reference=self.f.reference)])}
    def test_factory_two_gates_and_ambiguous_config_no_io(self):
        connect=Mock(side_effect=AssertionError());clock=Mock(side_effect=AssertionError())
        env=self.config()
        for args in ({},{'enabled':False},{'enabled':1}):
            with self.assertRaisesRegex(ValueError,'^WRITE enrollment configuration unavailable$'):
                build_write_enrollment_application(env,connect=connect,clock=clock,**args)
        for key,value in (('NEXUS_GOOGLE_WRITE_ENROLLMENT_ENABLED','0'),('NEXUS_GOOGLE_ORIGIN','http://invalid'),
                          ('NEXUS_GOOGLE_WRITE_ENROLLMENTS_JSON','[]'),
                          ('NEXUS_GOOGLE_WRITE_ENROLLMENTS_JSON',json.dumps(json.loads(env['NEXUS_GOOGLE_WRITE_ENROLLMENTS_JSON'])*2))):
            with self.assertRaises(ValueError):build_write_enrollment_application(env|{key:value},enabled=True,connect=connect,clock=clock)
        connect.assert_not_called();clock.assert_not_called()
    def test_factory_default_connector_reuses_scram_helper_lazily(self):
        sentinel = Mock(autocommit=False)
        sentinel.cursor.return_value.fetchone.return_value = ('read committed',)
        env = self.config()
        with patch('nexus_adaptacao.google_service_scram_pg.connect_service', return_value=sentinel) as connect:
            app = build_write_enrollment_application(env, enabled=True,
                certificates=dict(self.f.e.verifier.certificates),
                certificates_valid_until=self.f.e.verifier.certificates_valid_until,
                flow_factory=self.f.flow, clock=self.f.clock)
            connect.assert_not_called()
            core = next(iter(app._cores.values()))
            with core._intents._tx() as cursor:
                self.assertIs(sentinel.cursor.return_value, cursor)
            sentinel.commit.assert_called_once_with()
            sentinel.close.assert_called_once_with()
            connect.assert_called_once_with(env['NEXUS_META_POSTGRES_DSN'],
                sslmode='require', connect_timeout=5, autocommit=False,
                options='-c statement_timeout=5000 -c lock_timeout=2000')

    def test_factory_actual_typed_wiring_with_synthetic_repository_delegates(self):
        methods=[(PostgresOperatorLoginStore,'load_session_by_digest',self.f.sessions),
            (PostgresWritePolicyRepository,'load_policy',self.f.policy.load_policy),
            (PostgresWriteOAuthIntentStore,'store_intent',self.f.intents.store_intent),
            (PostgresWriteOAuthIntentStore,'claim_write_intent',self.f.intents.claim_write_intent),
            (PostgresWriteCredentialVault,'store_verified',self.f.vault.store_verified)]
        # Capture bound real methods before patching; each delegate uses its
        # synthetic DBAPI adapter, not manufactured authority return values.
        patches=[patch.object(cls,name,side_effect=delegate) for cls,name,delegate in methods]
        for p in patches:p.start();self.addCleanup(p.stop)
        connect=Mock(side_effect=AssertionError('No real DB'))
        self.app=build_write_enrollment_application(self.config(),enabled=True,
            certificates=dict(self.f.e.verifier.certificates),certificates_valid_until=self.f.e.verifier.certificates_valid_until,
            connect=connect,flow_factory=self.f.flow,clock=self.f.clock)
        connect.assert_not_called();self.f.clock.assert_not_called()
        state=self.begin();self.assertEqual(200,self.complete(state)['status']);connect.assert_not_called()
    def test_registry_separate_from_readonly_and_javascript_no_auto_requests(self):
        from nexus_adaptacao.google_integration_runtime import ROUTES
        self.assertFalse(set(WRITE_ENROLLMENT_ROUTES)&set(ROUTES))
        code=r'''
const vm=require('vm'),assert=require('assert');
async function run(fail=false){let calls=[],nav=[],handlers={},button={},out={},release;const gate=new Promise(r=>release=r);
const ctx={URL,document:{getElementById:id=>id==='write-completed'?null:id==='write-consent'?button:out},window:{addEventListener:(n,f)=>handlers[n]=f,location:{assign:x=>nav.push(x)}},fetch:async(url,o)=>{calls.push([url,o]);if(calls.length===1)await gate;return {ok:!fail,json:async()=>url.endsWith('/session')?{csrf_token:'proof'}:{redirect:'https://accounts.google.com/o/oauth2/v2/auth'}};}};
vm.runInNewContext(SCRIPT,ctx);assert.equal(calls.length,0);let a=button.onclick(),b=button.onclick();assert.equal(calls.length,1);release();await Promise.all([a,b]);assert.equal(calls.length,fail?1:2);await button.onclick();assert.equal(calls.length,fail?1:2);assert.equal(nav.length,fail?0:1);assert(calls.every(([u,o])=>o.method==='POST'&&o.credentials==='same-origin'&&o.redirect==='error'));}
(async()=>{await run();await run(true);let saved=[];vm.runInNewContext(SCRIPT,{document:{getElementById:()=>true},history:{replaceState:(...v)=>saved.push(v)}});assert.equal(saved[0][2],'/operator/calendar/write');})().catch(e=>{console.error(e);process.exit(1)});
'''.replace('SCRIPT',json.dumps(SCRIPT))
        result=subprocess.run(['node','-e',code],capture_output=True,text=True,timeout=10)
        self.assertEqual(0,result.returncode,result.stderr)


if __name__=='__main__':unittest.main()
