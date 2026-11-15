"""Routing regression: pair cookies must not force re-enrollment of an operator."""
from datetime import datetime,timezone
import io
import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import MagicMock,patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'nexus_integrado'))
from nexus_adaptacao.google_integration_runtime import GoogleIntegrationRuntime
from nexus_adaptacao.google_operator_ceremony import BROWSER_COOKIE
from nexus_adaptacao.google_operator_login_http import GoogleOperatorLoginHTTP
from nexus_adaptacao.google_operator_login_ui import NormalLoginUI,RENEW_PAGE,SCRIPT,LOGIN_UI_ROUTES


class ReturningOperatorLoginRoute(unittest.TestCase):
    def setUp(self):
        self.origin='https://fixture.example'
        self.login=object.__new__(GoogleOperatorLoginHTTP)
        self.login.enabled=True
        self.login.bootstrap=None
        self.login.origin=self.origin
        self.login.callback_path='/operator/login/callback'
        self.login.browser_store=MagicMock()
        self.login.clock=lambda:datetime.now(timezone.utc)
        self.runtime=GoogleIntegrationRuntime({'NEXUS_GOOGLE_ENROLLMENT_ENABLED':'1','NEXUS_GOOGLE_ORIGIN':self.origin})

    def request(self,*,accept='text/html',method='GET',host='fixture.example',query='',path=RENEW_PAGE):
        responses=[]
        env=dict(PATH_INFO=path,REQUEST_METHOD=method,HTTP_HOST=host,QUERY_STRING=query,
            HTTP_ACCEPT=accept,HTTP_COOKIE=BROWSER_COOKIE+'='+'A'*43,CONTENT_LENGTH='0')
        env['wsgi.url_scheme']='https'
        with patch('nexus_adaptacao.google_integration_runtime.configuration_status',return_value={'enabled':True,'missing_settings':[]}),patch.object(self.runtime,'_backend_apps',return_value=(object(),self.login)),patch('nexus_adaptacao.google_integration_runtime.build_ceremony') as ceremony:
            body=self.runtime(env,lambda s,h:responses.append((s,h)))
        return responses[0],b''.join(body),ceremony

    def test_existing_login_html_works_with_old_pair_cookie_without_bootstrap(self):
        response,body,ceremony=self.request()
        self.assertEqual(response[0],'200 OK')
        self.assertIn(b'Entrar com Google',body)
        ceremony.assert_not_called()
        self.login.browser_store.put_start.assert_not_called()
        self.assertIsNone(self.login.bootstrap)

    def test_json_preflight_uses_normal_core_and_persists_only_start_challenge(self):
        response,body,ceremony=self.request(accept='application/json')
        self.assertEqual(response[0],'200 OK')
        data=json.loads(body)
        self.assertFalse(data['operator_authenticated'])
        self.assertFalse(data['google_connected'])
        self.assertIn('csrf_token',data)
        self.login.browser_store.put_start.assert_called_once()
        ceremony.assert_not_called()
        self.assertIsNone(self.login.bootstrap)

    def test_same_origin_method_and_query_guards_retained(self):
        for kwargs,status in ((dict(host='foreign.example'),'400'),(dict(method='POST'),'405'),(dict(query='bootstrap=x'),'400')):
            with self.subTest(kwargs=kwargs):
                response,_,_=self.request(**kwargs)
                self.assertTrue(response[0].startswith(status))

    def test_ui_rejects_any_bootstrap_injection(self):
        self.login.bootstrap=object()
        with self.assertRaises(ValueError):NormalLoginUI(self.login)

    def test_script_preserves_browser_csrf_and_fixed_google_origin(self):
        self.assertIn("fetch('/operator/login/renew'",SCRIPT)
        self.assertIn("'X-CSRF-Token':proof.csrf_token",SCRIPT)
        self.assertIn("target.origin!=='https://accounts.google.com'",SCRIPT)
        self.assertIn(RENEW_PAGE,LOGIN_UI_ROUTES)

    def test_mobile_entry_allows_exact_normal_login_routes(self):
        with patch.dict(os.environ,{},clear=True),patch('logging.Logger.warning'):
            from nexus_adaptacao.mobile_calendar_auth_wsgi import PUBLIC_ROUTES
        self.assertTrue(set(LOGIN_UI_ROUTES)<=PUBLIC_ROUTES)
        self.assertNotIn('/operator/approve',PUBLIC_ROUTES)

    def test_callback_factory_preserves_explicit_finite_pilot_session_profile(self):
        from nexus_adaptacao import google_integration_runtime as runtime
        from types import SimpleNamespace
        env={'NEXUS_GOOGLE_ENROLLMENT_ENABLED':'1','NEXUS_GOOGLE_ORIGIN':self.origin,
            'NEXUS_GOOGLE_ENROLLMENT_POSTGRES_DSN':'postgresql://nexus_pilot_runtime_v1:fixture@fixture/nexus_whatsapp_inbox_teste',
            'NEXUS_GOOGLE_CLIENT_ID':'fixture','NEXUS_GOOGLE_CLIENT_SECRET':'fixture',
            runtime.PILOT_PROFILE_SETTING:'two-hour-v1'}
        deps=SimpleNamespace(connect=lambda:None,cipher=object(),index_key=b'i'*32)
        with patch.object(runtime,'build_storage_dependencies',return_value=deps),patch.object(runtime,'PostgresOperatorLoginStore'),patch.object(runtime,'PostgresOperatorIdentificationStore'),patch.object(runtime,'GoogleWebClientSecret'),patch.object(runtime,'GoogleLoginIdentityVerifier'),patch.object(runtime,'build_identification_application'),patch.object(runtime,'GoogleOperatorLogin') as core:
            app=runtime.build_ceremony(env,cert_fetch=lambda now:({},now))
            app.components((None,None,None,None,None))
        self.assertEqual(core.call_args.kwargs['app_session_seconds'],8100)


if __name__=='__main__':unittest.main()
