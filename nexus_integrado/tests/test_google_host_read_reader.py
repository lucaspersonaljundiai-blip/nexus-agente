"""Offline host READ composition with synthetic session, policy and pages."""
import json
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from types import SimpleNamespace
from unittest.mock import Mock
from nexus_adaptacao.google_gate import CalendarScope
from nexus_adaptacao.google_oauth_backend_http import OperatorContext
from nexus_adaptacao.google_oauth_operator_session import (
    GoogleOAuthOperatorSessionResolver,AuthenticatedOperatorSession,COOKIE_NAME)
from nexus_adaptacao.google_oauth_pg_storage import StoredGoogleReadCredential,PostgresOAuthStorage,EnvelopeCipher
from nexus_adaptacao.google_operator_calendar_reader import CurrentCalendarReadPolicy,GoogleOperatorCalendarReader
from nexus_adaptacao.google_read_consent_ui import ReadConsentUI,PAGE
from nexus_adaptacao.google_host_read_reader import build_host_reader

NOW=datetime(2026,10,29,12,tzinfo=timezone.utc)
READ='https://www.googleapis.com/auth/calendar.events.readonly'
ORIGIN='https://clinic.example.invalid'
class Keys:
    def active(self):return 'fixture',b'e'*32
    def get(self,key):return b'e'*32
class HostReadTests(unittest.TestCase):
    def setUp(self):
        self.now=NOW;self.token='s'*43
        self.ctx=OperatorContext('i'*48,'op','clinic','fixture@calendar.invalid','subject','c'*48,NOW+timedelta(hours=3))
        self.record=AuthenticatedOperatorSession(self.ctx,NOW-timedelta(minutes=1),False,True)
        self.digest=sha256(b'nexus-operator-session-v1\x00'+self.token.encode()).digest()
        self.resolve=GoogleOAuthOperatorSessionResolver(origin=ORIGIN,
            load_session_by_digest=lambda digest:self.record if digest==self.digest else None,clock=lambda:self.now)
        scope=CalendarScope(self.ctx.calendar_id,'professional','unit')
        self.policy=CurrentCalendarReadPolicy('op','clinic','subject',scope,'UTC','1',NOW+timedelta(hours=2),True,True,False,False)
        self.credential=StoredGoogleReadCredential('clinic',self.ctx.calendar_id,'subject','x'*40,NOW+timedelta(hours=1),(READ,'openid'))
        self.pages=[];self.policy_calls=0
        def policy(ctx): self.policy_calls+=1;return self.policy
        self.load_policy=policy
        self.page=Mock(side_effect=lambda url,headers:self.pages.pop(0))
        self.reader=GoogleOperatorCalendarReader(resolve_operator=self.resolve,load_read_policy=policy,
            load_credential=lambda binding:self.credential,page_loader=self.page,clock=lambda:self.now,enabled=True)
        self.oauth=SimpleNamespace(enabled=True,identity_profile_enabled=True,
            identity_verifier=SimpleNamespace(allowlist=frozenset({('op','clinic',self.ctx.calendar_id,'subject')})),
            preflight=SimpleNamespace(allowed={'clinic':(self.ctx.calendar_id,)}),
            resolve_operator=self.resolve,origin=ORIGIN,clock=lambda:self.now)
        self.ui=ReadConsentUI(self.oauth,reader=self.reader)
    def call(self,**changes):
        env={'PATH_INFO':PAGE+'/check','REQUEST_METHOD':'POST','QUERY_STRING':'',
          'wsgi.url_scheme':'https','HTTP_HOST':'clinic.example.invalid','HTTP_ORIGIN':ORIGIN,
          'CONTENT_LENGTH':'0','HTTP_COOKIE':COOKIE_NAME+'='+self.token,'HTTP_X_CSRF_TOKEN':self.ctx.csrf_token}|changes
        result={};body=b''.join(self.ui(env,lambda status,headers:result.update(status=int(status[:3]))))
        result['body']=json.loads(body);return result
    def test_two_page_success_is_count_only_and_revalidated(self):
        self.pages=[{'items':[],'nextPageToken':'next'},{'items':[]}]
        result=self.call();self.assertEqual(result['status'],200)
        self.assertTrue(result['body']['read_confirmed']);self.assertFalse(result['body']['availability_confirmed'])
        self.assertEqual(result['body']['busy_count'],0);self.assertEqual(self.page.call_count,2)
        self.assertGreaterEqual(self.policy_calls,6)
        self.assertNotIn('subject',repr(result));self.assertNotIn('x'*40,repr(result))
    def test_absent_expired_or_revoked_session_fails(self):
        self.assertEqual(self.call(HTTP_COOKIE='')['status'],401)
        self.record=replace(self.record,revoked=True);self.assertEqual(self.call()['status'],401)
        self.record=replace(self.record,revoked=False,context=replace(self.ctx,expires_at=NOW))
        self.assertEqual(self.call()['status'],401);self.page.assert_not_called()
    def test_missing_or_revoked_consent_and_foreign_bindings_fail(self):
        for change in ({'read_authorized':False},{'clinic_consented':False},{'revoked':True},
                       {'paused':True},{'google_account':'foreign'},{'clinic_id':'foreign'},
                       {'scope':CalendarScope('foreign','professional','unit')}):
            with self.subTest(change=change):
                old=self.policy;self.policy=replace(old,**change)
                r=self.call();self.assertEqual(r['status'],503);self.assertFalse(r['body']['read_confirmed']);self.policy=old
        self.credential=replace(self.credential,google_account='foreign')
        self.assertEqual(self.call()['status'],503);self.page.assert_not_called()
    def test_revalidation_discards_partial_results(self):
        def page(url,headers):
            self.policy=replace(self.policy,revoked=True,permission_version='2')
            return {'items':[],'nextPageToken':'next'}
        self.page.side_effect=page
        r=self.call();self.assertEqual(r['status'],503)
        self.assertFalse(r['body']['read_confirmed']);self.assertNotIn('busy_count',r['body'])
        self.assertEqual(self.page.call_count,1)
    def test_session_revoked_during_page_discards_result(self):
        def page(url,headers):
            self.record=replace(self.record,revoked=True)
            return {'items':[]}
        self.page.side_effect=page
        result=self.call();self.assertEqual(result['status'],503)
        self.assertFalse(result['body']['read_confirmed']);self.assertNotIn('busy_count',result['body'])
        self.assertEqual(self.page.call_count,1)
    def test_absent_and_expired_credential_rejected_before_provider(self):
        for value in (None,replace(self.credential,expires_at=NOW+timedelta(seconds=30))):
            with self.subTest(kind=type(value).__name__):
                old=self.credential;self.credential=value
                result=self.call();self.assertEqual(result['status'],503)
                self.assertFalse(result['body']['read_confirmed']);self.credential=old
        self.page.assert_not_called()

    def test_provider_timeout_or_incomplete_response_never_claims_read(self):
        for response in (TimeoutError('sensitive provider data'),{'items':[],'nextPageToken':''}):
            with self.subTest(kind=type(response).__name__):
                self.page.reset_mock();self.page.side_effect=response if isinstance(response,Exception) else None
                self.page.return_value=response
                r=self.call();self.assertEqual(r['status'],503)
                self.assertFalse(r['body']['read_confirmed']);self.assertNotIn('busy_count',r['body'])
                self.assertNotIn('sensitive',repr(r))
    def test_origin_csrf_and_default_off(self):
        self.assertEqual(self.call(HTTP_ORIGIN='https://foreign.invalid')['status'],400)
        self.assertEqual(self.call(HTTP_X_CSRF_TOKEN='wrong')['status'],403)
        self.ui=ReadConsentUI(self.oauth);self.assertEqual(self.call()['status'],503)
        self.page.assert_not_called()
    def test_runtime_mount_default_off_and_explicit_injection(self):
        from nexus_adaptacao import google_integration_runtime as runtime
        config={k:'fixture' for k in runtime._REQUIRED}
        config['NEXUS_GOOGLE_OAUTH_ENABLED']='1';config['NEXUS_GOOGLE_ORIGIN']=ORIGIN
        factory=Mock(return_value=self.reader)
        env={'PATH_INFO':PAGE+'/check','REQUEST_METHOD':'POST','QUERY_STRING':'',
          'wsgi.url_scheme':'https','HTTP_HOST':'clinic.example.invalid','HTTP_ORIGIN':ORIGIN,
          'CONTENT_LENGTH':'0','HTTP_COOKIE':COOKIE_NAME+'='+self.token,'HTTP_X_CSRF_TOKEN':self.ctx.csrf_token}
        def run(reader_factory):
            runtime_app=runtime.GoogleIntegrationRuntime(config,cert_fetch=lambda now:({},now+timedelta(minutes=1)),
                builder=lambda *args,**kw:(self.oauth,None),read_reader_factory=reader_factory)
            result={};body=b''.join(runtime_app(env,lambda status,headers:result.update(status=int(status[:3]))))
            return result['status'],json.loads(body)
        self.assertEqual(run(None)[0],503)
        self.pages=[{'items':[]}];status,body=run(factory)
        self.assertEqual(status,200);self.assertTrue(body['read_confirmed']);factory.assert_called_once_with(self.oauth)
        factory.reset_mock();env['HTTP_X_CSRF_TOKEN']='wrong'
        self.assertEqual(run(factory)[0],403);factory.assert_not_called()

    def test_factory_is_explicit_and_does_not_open_database(self):
        connect=Mock(side_effect=AssertionError('No DB'))
        vault=PostgresOAuthStorage(connect,EnvelopeCipher(Keys()),clock=lambda:self.now,index_key=b'i'*32,identity_profile_enabled=True)
        oauth=SimpleNamespace(enabled=True,identity_profile_enabled=True,resolve_operator=self.resolve,vault=vault,clock=lambda:self.now)
        with self.assertRaises(ValueError):build_host_reader(oauth=oauth,page_loader=self.page)
        reader=build_host_reader(oauth=oauth,page_loader=self.page,enabled=True)
        self.assertIs(type(reader),GoogleOperatorCalendarReader);connect.assert_not_called();self.page.assert_not_called()
        self.assertIs(reader._resolve,self.resolve)

if __name__=='__main__':unittest.main()
