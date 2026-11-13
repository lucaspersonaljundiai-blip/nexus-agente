"""Actual UI + host factory + resolver + reader + parser, synthetic storage/HTTP."""
import unittest,json
from dataclasses import replace
from datetime import datetime,timedelta,timezone
from types import SimpleNamespace
from unittest.mock import patch,Mock
from nexus_adaptacao.google_read_consent_ui import ReadConsentUI,PAGE
from nexus_adaptacao.google_host_read_reader import build_host_reader
from nexus_adaptacao.google_oauth_backend_http import OperatorContext
from nexus_adaptacao.google_oauth_operator_session import GoogleOAuthOperatorSessionResolver,AuthenticatedOperatorSession
from nexus_adaptacao.google_operator_calendar_reader import CurrentCalendarReadPolicy
from nexus_adaptacao.google_calendar_read_policy_pg import PostgresCalendarReadPolicyRepository
from nexus_adaptacao.google_oauth_pg_storage import EnvelopeCipher,PostgresOAuthStorage,StoredGoogleReadCredential
from nexus_adaptacao.google_gate import CalendarScope
from nexus_adaptacao.google_readonly import CalendarProviderHTTPError
NOW=datetime(2026,1,1,tzinfo=timezone.utc);READ='https://www.googleapis.com/auth/calendar.events.readonly'
class Tests(unittest.TestCase):
 def setUp(self):
  self.context=OperatorContext('s'*32,'op','clinic','test-calendar','subject','c'*32,NOW+timedelta(minutes=15))
  self.record=AuthenticatedOperatorSession(self.context,NOW-timedelta(minutes=1),False,True)
  self.resolver=GoogleOAuthOperatorSessionResolver(origin='https://nexus.invalid',load_session_by_digest=lambda d:self.record,clock=lambda:NOW)
  self.policy=CurrentCalendarReadPolicy('op','clinic','subject',CalendarScope('test-calendar','professional','unit'),'America/Sao_Paulo','1',NOW+timedelta(hours=1),True,True,False,False)
  self.credential=StoredGoogleReadCredential('clinic','test-calendar','subject','synthetic-token-only-fixture',NOW+timedelta(hours=1),(READ,'openid'))
  self.connect=Mock(side_effect=AssertionError('No real database allowed'))
  cipher=EnvelopeCipher(SimpleNamespace(active=lambda:('synthetic',b'k'*32),get=lambda k:b'k'*32))
  vault=PostgresOAuthStorage(self.connect,cipher,clock=lambda:NOW,index_key=b'i'*32,identity_profile_enabled=True)
  self.oauth=SimpleNamespace(enabled=True,identity_profile_enabled=True,origin='https://nexus.invalid',resolve_operator=self.resolver,clock=lambda:NOW,vault=vault,identity_verifier=SimpleNamespace(allowlist={('op','clinic','test-calendar','subject')}),preflight=SimpleNamespace(allowed={'clinic':('test-calendar',)}))
  self.loader=Mock(return_value={'items':[]});self.vault_reads=0
  def load(v,b):self.vault_reads+=1;return self.credential
  self.p1=patch.object(PostgresCalendarReadPolicyRepository,'load_read_policy',lambda repo,c:self.policy);self.p1.start()
  self.p2=patch.object(PostgresOAuthStorage,'load_read_credential',load);self.p2.start()
  self.addCleanup(self.p1.stop);self.addCleanup(self.p2.stop)
  self.factory=lambda o:build_host_reader(oauth=o,page_loader=self.loader,enabled=True)
 def request(self,manual=True,**kw):
  e={'PATH_INFO':PAGE+'/check','REQUEST_METHOD':'POST','wsgi.url_scheme':'https','HTTP_HOST':'nexus.invalid','HTTP_ORIGIN':'https://nexus.invalid','HTTP_COOKIE':'__Host-nexus_operator_session='+'t'*43,'HTTP_X_CSRF_TOKEN':'c'*32};e.update(kw);out=[]
  body=ReadConsentUI(self.oauth,reader_factory=self.factory,manual_read_check=manual)(e,lambda s,h:out.append(s));return out[0],json.loads(b''.join(body))
 def test_success_real_reader_parser_no_availability_claim(self):
  st,b=self.request();self.assertEqual(st,'200 OK');self.assertTrue(b['read_confirmed']);self.assertFalse(b['availability_confirmed']);self.assertEqual(b['busy_count'],0);self.loader.assert_called_once();url,headers=self.loader.call_args.args;self.assertTrue(url.startswith('https://www.googleapis.com/calendar/v3/calendars/test-calendar/events?'));self.assertNotIn('synthetic-token',str(b));self.connect.assert_not_called()
 def test_missing_cookie(self):
  self.assertEqual(self.request(HTTP_COOKIE='')[0],'401 Unauthorized');self.loader.assert_not_called()
 def test_csrf(self):
  self.assertEqual(self.request(HTTP_X_CSRF_TOKEN='wrong')[0],'403 Forbidden');self.assertEqual(self.vault_reads,0);self.loader.assert_not_called()
 def test_off(self):
  self.assertEqual(self.request(manual=False)[0],'404 Not Found');self.loader.assert_not_called()
 def test_denied_policy_flags(self):
  for fields in [{'paused':True},{'revoked':True},{'read_authorized':False},{'clinic_consented':False},{'valid_until':NOW}]:
   original=self.policy;self.policy=replace(original,**fields);self.assertEqual(self.request()[0],'503 Service Unavailable');self.policy=original
  self.assertEqual(self.vault_reads,0);self.loader.assert_not_called()
 def test_foreign_policy_binding(self):
  self.policy=replace(self.policy,google_account='other');self.assertEqual(self.request()[0],'503 Service Unavailable');self.loader.assert_not_called()
 def test_foreign_credential(self):
  self.credential=replace(self.credential,calendar_id='other');self.assertEqual(self.request()[0],'503 Service Unavailable');self.loader.assert_not_called()
 def test_near_expired_token_no_refresh(self):
  self.credential=replace(self.credential,expires_at=NOW+timedelta(seconds=100));self.assertEqual(self.request()[0],'503 Service Unavailable');self.loader.assert_not_called()
 def test_policy_change_after_provider_discards_result(self):
  def page(*a):self.policy=replace(self.policy,paused=True);return {'items':[]}
  self.loader.side_effect=page;st,b=self.request();self.assertEqual(st,'503 Service Unavailable');self.assertFalse(b['read_confirmed']);self.assertNotIn('busy_count',b);self.loader.assert_called_once()
 def test_session_revoked_after_provider(self):
  def page(*a):self.record=replace(self.record,revoked=True);return {'items':[]}
  self.loader.side_effect=page;self.assertEqual(self.request()[0],'503 Service Unavailable');self.loader.assert_called_once()
 def test_http_failure_no_retry(self):
  self.loader.side_effect=CalendarProviderHTTPError(403,'insufficientPermissions');self.assertEqual(self.request()[0],'503 Service Unavailable');self.loader.assert_called_once()
 def test_incomplete_page_rejected(self):
  self.loader.return_value={'error':'synthetic'};self.assertEqual(self.request()[0],'503 Service Unavailable');self.loader.assert_called_once()
if __name__=='__main__':unittest.main()
