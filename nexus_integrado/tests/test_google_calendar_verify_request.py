"""First-party verify endpoint/UI with fake repos/pages; no network or PG."""
from dataclasses import replace
from datetime import timedelta, datetime, timezone
from io import BytesIO
import json
import subprocess
import unittest
from unittest.mock import Mock, patch
from nexus_adaptacao.google_calendar_handoff import CalendarHandoff, PAGE, READ_SCRIPT
from nexus_adaptacao.google_operator_calendar_reader import GoogleOperatorCalendarReader, CurrentCalendarReadPolicy
from nexus_adaptacao.google_oauth_pg_storage import StoredGoogleReadCredential
from nexus_adaptacao.google_gate import CalendarScope
from nexus_adaptacao.google_integration_runtime import GoogleIntegrationRuntime, _REQUIRED
import test_google_calendar_handoff as fixture


class VerifyRequestTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(patch.stopall)
        patch('socket.socket',side_effect=AssertionError('Network forbidden')).start()
        self.h=fixture.HandoffTests();self.h.setUp();self.addCleanup(self.h.doCleanups)
        ctx=self.h.f.ctx
        self.policy=CurrentCalendarReadPolicy(ctx.operator_id,ctx.clinic_id,ctx.expected_google_account,
            CalendarScope(ctx.calendar_id,'professional','unit'),'America/Sao_Paulo','1',
            ctx.expires_at,True,True,False,False)
        self.policies=Mock(side_effect=lambda _:self.policy)
        self.vault=Mock(return_value=StoredGoogleReadCredential(ctx.clinic_id,ctx.calendar_id,
            ctx.expected_google_account,fixture.ACCESS,fixture.NOW+timedelta(hours=1),
            ('https://www.googleapis.com/auth/calendar.events.readonly','openid')))
        self.pages=Mock(return_value={'items':[]})
        self.reader=GoogleOperatorCalendarReader(resolve_operator=self.h.resolver,
            load_read_policy=self.policies,load_credential=self.vault,page_loader=self.pages,
            clock=lambda:self.h.f.now,enabled=True)
        self.h.app=CalendarHandoff(self.h.backend,reader=self.reader)

    def verify(self,raw=None,**changes):
        if raw is None:
            raw=json.dumps({'period_start':fixture.NOW.isoformat(),
                            'period_end':(fixture.NOW+timedelta(hours=24)).isoformat()}).encode()
        return self.h.call(PAGE+'/verify','POST',**(dict(CONTENT_LENGTH=str(len(raw)),
            CONTENT_TYPE='application/json',**{'wsgi.input':BytesIO(raw)})|changes))

    def test_policy_probe_never_reads_credential_or_google_and_click_returns_minimal_evidence(self):
        self.assertIn(b'verify-read',self.h.call()['raw'])
        self.vault.assert_not_called();self.pages.assert_not_called()
        result=self.h.call(PAGE+'/read-session','POST')
        self.assertEqual(200,result['status']);self.assertTrue(result['body']['read_verification_allowed'])
        self.vault.assert_not_called();self.pages.assert_not_called()
        result=self.verify()
        self.assertEqual(200,result['status'])
        self.assertEqual({'read_verified','period_start','period_end','busy_intervals','calendar_writes'},set(result['body']))
        self.assertEqual(0,result['body']['busy_intervals']);self.pages.assert_called_once()

    def test_read_gate_off_leaves_consent_page_working(self):
        self.h.app=CalendarHandoff(self.h.backend)
        self.assertEqual(200,self.h.call()['status'])
        self.assertNotIn(b'verify-read',self.h.call()['raw'])
        self.assertEqual(503,self.verify()['status']);self.pages.assert_not_called()

    def test_origin_csrf_query_body_and_window_rejected_before_provider(self):
        for change in ({'HTTP_ORIGIN':None},{'HTTP_ORIGIN':'https://evil.invalid'},
                       {'HTTP_X_CSRF_TOKEN':'wrong'},{'QUERY_STRING':'clinic=foreign'},
                       {'CONTENT_TYPE':'text/plain'},{'CONTENT_LENGTH':'257'},
                       {'CONTENT_LENGTH':'9'*10000},
                       {'HTTP_TRANSFER_ENCODING':'chunked'}):
            with self.subTest(change=change):self.assertGreaterEqual(self.verify(**change)['status'],400)
        valid={'period_start':fixture.NOW.isoformat(),'period_end':(fixture.NOW+timedelta(hours=24)).isoformat()}
        for data in (valid|{'clinic_id':'foreign'},valid|{'period_start':True},
                     valid|{'period_start':'2026-10-23T12:00:00'},
                     valid|{'period_end':(fixture.NOW+timedelta(hours=25)).isoformat()},
                     {k:(fixture.NOW+timedelta(days=90+i)).isoformat() for i,k in enumerate(valid)}):
            self.assertEqual(400,self.verify(json.dumps(data).encode())['status'])
        self.assertEqual(400,self.verify(b'{"period_start":"a","period_start":"b","period_end":"c"}')['status'])
        self.pages.assert_not_called();self.vault.assert_not_called()

    def test_current_policy_and_session_rechecked_after_probe(self):
        self.assertEqual(200,self.h.call(PAGE+'/read-session','POST')['status'])
        self.policy=replace(self.policy,revoked=True)
        self.assertEqual(503,self.verify()['status']);self.pages.assert_not_called()
        self.assertEqual(403,self.h.call(PAGE+'/read-session','POST')['status'])
        self.h.record=replace(self.h.record,revoked=True)
        self.assertEqual(401,self.verify()['status'])

    def test_read_session_crosssite_probe_denied_and_failures_redacted(self):
        for change in ({'HTTP_ORIGIN':None},{'HTTP_X_NEXUS_CALENDAR_UI':None}):
            self.assertEqual(403,self.h.call(PAGE+'/read-session','POST',**change)['status'])
        self.pages.side_effect=RuntimeError(fixture.ACCESS)
        result=self.verify();self.assertEqual(503,result['status'])
        self.assertEqual({'error':'calendar_read_unavailable','review_required':True},result['body'])

    def test_runtime_dispatch_gates_and_injected_composition(self):
        env={name:'fixture' for name in _REQUIRED}
        env.update(NEXUS_GOOGLE_ORIGIN=fixture.ORIGIN,NEXUS_GOOGLE_OAUTH_ENABLED='1')
        builder=Mock(return_value=self.reader);cert=Mock(side_effect=AssertionError())
        runtime=GoogleIntegrationRuntime(env,cert_fetch=cert,calendar_reader_builder=builder)
        runtime._apps=(self.h.backend,Mock(side_effect=AssertionError()))
        runtime._expires=datetime.now(timezone.utc)+timedelta(hours=1);self.h.app=runtime
        self.assertEqual(503,self.verify()['status']);builder.assert_not_called();cert.assert_not_called()
        env['NEXUS_GOOGLE_CALENDAR_READ_ENABLED']='1'
        self.assertEqual(200,self.verify()['status']);builder.assert_called_once_with(env,enabled=True)

    def test_javascript_only_click_reads_no_auto_retry_or_double_click(self):
        code=r'''
const vm=require('vm'),assert=require('assert');let handlers={},calls=[],button={},status={};
let release;const gate=new Promise(r=>release=r);
const ctx={Date,Number,document:{getElementById:id=>id==='verify-read'?button:status},window:{addEventListener:(n,f)=>handlers[n]=f},fetch:async(url,opts)=>{calls.push([url,opts]);if(url.endsWith('/verify'))await gate;return {ok:true,json:async()=>url.endsWith('read-session')?{csrf_token:'proof',read_verification_allowed:true}:{read_verified:true,busy_intervals:0}};}};
(async()=>{vm.runInNewContext(SCRIPT,ctx);assert.equal(calls.length,0);await handlers.pageshow();assert.equal(calls.length,1);assert.equal(button.hidden,false);
let a=button.onclick(),b=button.onclick();assert.equal(calls.length,2);release();await Promise.all([a,b]);await button.onclick();assert.equal(calls.length,2);assert.equal(button.disabled,true);
assert(calls.every(([u,o])=>o.method==='POST'&&o.credentials==='same-origin'&&o.redirect==='error'));handlers.pagehide();assert.equal(button.disabled,true);})();
'''.replace('SCRIPT',json.dumps(READ_SCRIPT))
        result=subprocess.run(['node','-e',code],capture_output=True,text=True,timeout=10)
        self.assertEqual(0,result.returncode,result.stderr)


if __name__=='__main__':unittest.main()
