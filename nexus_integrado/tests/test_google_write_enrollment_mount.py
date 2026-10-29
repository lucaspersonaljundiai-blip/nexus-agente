"""Lazy WRITE host dispatch/cache contracts with fake certificate fetch/apps.

No network/DB/provider; exact host bodies are AST-selected as in routing tests.
"""
from datetime import timedelta
import json
import io
import os
import unittest
from unittest.mock import Mock,patch
from nexus_adaptacao import google_integration_runtime as gi
from nexus_adaptacao.google_write_enrollment_runtime import GoogleWriteEnrollmentRuntime
from nexus_adaptacao.google_write_enrollment_http import PAGE,CALLBACK,WRITE_ENROLLMENT_ROUTES
import test_google_write_enrollment_http as http_fixture
from nexus_adaptacao.meta_webhook_application import application as host_application


class WriteMountTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):http_fixture.WriteHTTPTests.setUpClass()
    def setUp(self):
        self.h=http_fixture.WriteHTTPTests();self.h.setUp();self.addCleanup(self.h.doCleanups)
        self.env=self.h.config();self.now=self.h.f.e.now;self.calls=[]
        self.fetch=Mock(side_effect=lambda now:(dict(self.h.f.e.verifier.certificates),now+timedelta(hours=1)))
        def application(e,start):
            self.calls.append(e);start('200 OK',[('Content-Type','application/json')]);return [b'{"fixture":true}']
        self.application=application;self.builder=Mock(return_value=application)
        self.clock=Mock(side_effect=lambda:self.now)
        self.runtime=GoogleWriteEnrollmentRuntime(self.env,cert_fetch=self.fetch,builder=self.builder,clock=self.clock)
    def request(self,path=PAGE,method='GET',**changes):
        env=self.h.f.env|{'PATH_INFO':path,'REQUEST_METHOD':method,'QUERY_STRING':''}|changes
        out={};raw=b''.join(self.runtime(env,lambda status,headers:out.update(status=int(status[:3]),headers=dict(headers))))
        out['body']=json.loads(raw);return out
    def test_dedicated_runtime_uses_explicit_guarded_connection_no_admin_setting(self):
        setting='NEXUS_GOOGLE_ENROLLMENT_POSTGRES_DSN'
        self.env[setting]='postgresql://nexus_pilot_runtime_v1:fixture@fixture.invalid/db'
        self.env['NEXUS_META_POSTGRES_DSN']='postgresql://admin:SECRET@other.invalid/db'
        connection=Mock(side_effect=AssertionError('no DB'))
        self.runtime=GoogleWriteEnrollmentRuntime(self.env,cert_fetch=self.fetch,builder=self.builder,
            clock=self.clock,dsn_setting=setting,connect=connection)
        self.assertEqual(self.request()['status'],200)
        settings=self.builder.call_args.args[0]
        self.assertNotIn('NEXUS_META_POSTGRES_DSN',settings)
        self.assertEqual(settings[setting],self.env[setting])
        self.assertEqual(self.builder.call_args.kwargs['dsn_setting'],setting)
        self.assertIs(self.builder.call_args.kwargs['connect'],connection)
        connection.assert_not_called()
    def test_dedicated_setting_never_falls_back_or_accepts_admin(self):
        setting='NEXUS_GOOGLE_ENROLLMENT_POSTGRES_DSN'
        for value in (None,'postgresql://admin@fixture.invalid/db',
                      'postgresql://nexus_pilot_runtime_v1@fixture.invalid/db?user=admin'):
            self.env[setting]=value
            self.runtime=GoogleWriteEnrollmentRuntime(self.env,cert_fetch=self.fetch,builder=self.builder,
                clock=self.clock,dsn_setting=setting)
            self.assertEqual(self.request()['status'],503)
        self.fetch.assert_not_called();self.builder.assert_not_called()
    def test_integration_dispatch_forwards_dedicated_custody(self):
        connection=Mock(side_effect=AssertionError('no DB'))
        runtime=gi.GoogleIntegrationRuntime({},dsn_setting='NEXUS_GOOGLE_ENROLLMENT_POSTGRES_DSN',write_connect=connection)
        with patch('nexus_adaptacao.google_write_enrollment_runtime.GoogleWriteEnrollmentRuntime',return_value=self.runtime) as factory:
            env=self.h.f.env|{'PATH_INFO':PAGE,'REQUEST_METHOD':'GET','QUERY_STRING':''}
            out={};runtime(env,lambda status,headers:out.update(status=status))
            self.assertTrue(out['status'].startswith('200'))
            self.assertEqual(factory.call_args.kwargs['dsn_setting'],'NEXUS_GOOGLE_ENROLLMENT_POSTGRES_DSN')
            self.assertIs(factory.call_args.kwargs['connect'],connection)
        connection.assert_not_called()
    def test_dedicated_actual_factory_reuses_connection_and_no_create(self):
        from nexus_adaptacao.google_write_enrollment_runtime import build_write_enrollment_application
        setting='NEXUS_GOOGLE_ENROLLMENT_POSTGRES_DSN'
        self.env[setting]='postgresql://nexus_pilot_runtime_v1:fixture@fixture.invalid/db'
        self.env.pop('NEXUS_META_POSTGRES_DSN')
        connection=Mock(side_effect=AssertionError('no DB'))
        app=build_write_enrollment_application(self.env,certificates=dict(self.h.f.e.verifier.certificates),
            certificates_valid_until=self.now+timedelta(minutes=5),clock=self.clock,enabled=True,
            dsn_setting=setting,connect=connection)
        for core in app._cores.values():
            self.assertIs(core._policy._db._connect,connection)
            self.assertIs(core._intents._connect,connection)
            self.assertIs(core._vault._db._connect,connection)
        connection.assert_not_called()
    def test_import_construction_disabled_and_bad_config_no_io(self):
        self.fetch.assert_not_called();self.builder.assert_not_called();self.clock.assert_not_called()
        self.env['NEXUS_GOOGLE_WRITE_ENROLLMENT_ENABLED']='0'
        self.assertEqual(503,self.request()['status'])
        self.env['NEXUS_GOOGLE_WRITE_ENROLLMENT_ENABLED']='1';self.env['NEXUS_GOOGLE_WRITE_ENROLLMENTS_JSON']='[]'
        self.assertEqual(503,self.request()['status'])
        self.fetch.assert_not_called();self.builder.assert_not_called();self.clock.assert_not_called()
    def test_request_boundary_before_certificate_io(self):
        for changes in ({'HTTP_HOST':'foreign.invalid'},{'wsgi.url_scheme':'http'},
                        {'HTTP_ORIGIN':'https://foreign.invalid'},{'QUERY_STRING':'clinic=foreign'},
                        {'CONTENT_LENGTH':'1'},{'HTTP_TRANSFER_ENCODING':'chunked'}):
            self.assertEqual(400,self.request(**changes)['status'])
        self.assertEqual(400,self.request(PAGE+'/start','POST',HTTP_ORIGIN=None)['status'])
        self.assertEqual(405,self.request(PAGE,'POST')['status'])
        self.fetch.assert_not_called();self.builder.assert_not_called()
        self.assertEqual(200,self.request(CALLBACK,HTTP_ORIGIN=None)['status'])
    def test_bounded_cache_expiry_and_any_configuration_change_rebuild(self):
        self.assertEqual(200,self.request()['status'])
        self.assertEqual(self.now+timedelta(minutes=5),self.builder.call_args.kwargs['certificates_valid_until'])
        self.request();self.assertEqual(1,self.fetch.call_count)
        self.env['NEXUS_GOOGLE_WRITE_ENROLLMENTS_JSON']=self.env['NEXUS_GOOGLE_WRITE_ENROLLMENTS_JSON'].replace('synthetic-enrollment-reference','new-approved-reference')
        self.request();self.assertEqual(2,self.fetch.call_count)
        self.now+=timedelta(minutes=5);self.request();self.assertEqual(3,self.fetch.call_count)
        self.env['NEXUS_GOOGLE_WRITE_ENROLLMENT_ENABLED']='0'
        self.assertEqual(503,self.request()['status']);self.assertEqual(3,self.fetch.call_count)
    def test_config_or_enable_change_during_fetch_never_caches_or_runs_app(self):
        def fetch(now):
            self.env['NEXUS_GOOGLE_WRITE_ENROLLMENT_ENABLED']='0'
            return {},now+timedelta(minutes=5)
        self.fetch.side_effect=fetch
        self.assertEqual(503,self.request()['status']);self.builder.assert_not_called()
        self.assertIsNone(self.runtime._app);self.assertEqual([],self.calls)
    def test_certificate_or_config_change_during_builder_rejects_before_app(self):
        def late(*args,**kwargs):
            self.now=kwargs['certificates_valid_until'];return self.application
        self.builder.side_effect=late
        self.assertEqual(503,self.request()['status']);self.assertIsNone(self.runtime._app)
        self.assertEqual([],self.calls)
        def changed(*args,**kwargs):
            self.env['NEXUS_GOOGLE_CLIENT_SECRET']='different-secret';return self.application
        self.builder.side_effect=changed
        self.assertEqual(503,self.request()['status']);self.assertIsNone(self.runtime._app)
        self.assertEqual([],self.calls)
    def test_rollback_and_output_failure_do_not_retry_application(self):
        output=Mock(side_effect=BrokenPipeError('fixture'))
        env=self.h.f.env|{'PATH_INFO':PAGE,'REQUEST_METHOD':'GET'}
        with self.assertRaises(BrokenPipeError):self.runtime(env,output)
        self.assertEqual(1,len(self.calls));output.assert_called_once()
        self.now-=timedelta(seconds=1)
        self.assertEqual(503,self.request()['status']);self.assertEqual(1,len(self.calls))
    def test_whole_host_boundary_mount_default_off_and_independent_readonly_gate(self):
        host=host_application
        disabled=gi.GoogleIntegrationRuntime({},cert_fetch=Mock(side_effect=AssertionError('No fetch')))
        with patch.object(gi,'application',disabled):
            for path,method in WRITE_ENROLLMENT_ROUTES.items():
                result={};raw=b''.join(host({'PATH_INFO':path,'REQUEST_METHOD':method},
                    lambda status,headers:result.update(status=int(status[:3]))))
                self.assertEqual(503,result['status']);self.assertNotIn(b'credential',raw)
        # WRITE dispatch deliberately precedes readonly OAuth configuration gate.
        independent=gi.GoogleIntegrationRuntime({})
        independent._write_runtime=self.runtime
        out={};env=self.h.f.env|{'PATH_INFO':PAGE,'REQUEST_METHOD':'GET'}
        with patch.object(gi,'application',independent):
            host(env,lambda status,headers:out.update(status=int(status[:3])))
        self.assertEqual(200,out['status']);self.assertEqual(1,len(self.calls))
    def test_all_new_routes_forward_exact_environ_and_output(self):
        host=host_application
        for path,method in WRITE_ENROLLMENT_ROUTES.items():
            env={'PATH_INFO':path,'REQUEST_METHOD':method};output=Mock();sentinel=[b'fixture']
            forwarded=Mock(return_value=sentinel)
            with patch.object(gi,'application',forwarded):self.assertIs(sentinel,host(env,output))
            forwarded.assert_called_once_with(env,output)


class SplitHostRegressionTests(unittest.TestCase):
    def request(self, path, method='GET', **changes):
        out = {}
        env = {'PATH_INFO': path, 'REQUEST_METHOD': method, 'QUERY_STRING': '',
               'wsgi.input': io.BytesIO(b'')} | changes
        out['body'] = b''.join(host_application(env, lambda status, headers:
            out.update(status=int(status[:3]), headers=dict(headers))))
        return out

    def test_six_read_login_routes_unchanged_and_forward_exact_objects(self):
        expected = {'/oauth/google/status': 'GET', '/oauth/google/start': 'POST',
            '/oauth/google/callback': 'GET', '/operator/login': 'GET',
            '/operator/login/start': 'POST', '/operator/login/callback': 'GET'}
        self.assertEqual(expected, {path: gi.ROUTES[path] for path in expected})
        self.assertEqual(set(expected) | gi.CEREMONY_ROUTES | gi.IDENTIFICATION_ROUTES | set(gi.READ_UI_ROUTES) | set(gi.LOGIN_UI_ROUTES) | set(gi.CONFIG_APPROVAL_ROUTES), set(gi.ROUTES))
        for path, method in expected.items():
            env = {'PATH_INFO': path, 'REQUEST_METHOD': method}
            start = Mock(); result = [b'unchanged-read-login']
            forwarded = Mock(return_value=result)
            with patch.object(gi, 'application', forwarded):
                self.assertIs(result, host_application(env, start))
            forwarded.assert_called_once_with(env, start)

    def test_disabled_write_zero_io_independent_of_read_gate_all_paths(self):
        for gate in (None, '0', 'true', 'yes'):
            for read in ('0', '1'):
                config = {'NEXUS_GOOGLE_OAUTH_ENABLED': read}
                if gate is not None: config['NEXUS_GOOGLE_WRITE_ENROLLMENT_ENABLED'] = gate
                no_io = Mock(side_effect=AssertionError('No I/O permitted'))
                runtime = gi.GoogleIntegrationRuntime(config, cert_fetch=no_io, builder=no_io)
                with patch.object(gi, 'application', runtime), \
                     patch('nexus_adaptacao.google_write_enrollment_runtime.fetch_google_certificates', no_io), \
                     patch('nexus_adaptacao.google_service_scram_pg.connect_service', no_io), \
                     patch('socket.socket', no_io):
                    for path, method in WRITE_ENROLLMENT_ROUTES.items():
                        result = self.request(path, method)
                        self.assertEqual(503, result['status'])
                        self.assertEqual('write_enrollment_disabled', json.loads(result['body'])['error'])
                        self.assertEqual('no-store', result['headers']['Cache-Control'])
                no_io.assert_not_called()

    def test_health_whatsapp_disabled_and_probe_are_not_google_dispatch(self):
        google = Mock(side_effect=AssertionError('Not a Google route'))
        with patch.object(gi, 'application', google), patch.dict(os.environ, {}, clear=True):
            self.assertEqual((200, b'alive'), tuple(self.request('/healthz')[k] for k in ('status', 'body')))
            self.assertEqual(503, self.request('/webhooks/whatsapp')['status'])
            for path in (PAGE+'/', PAGE+'/create', PAGE+'/callback/other', '/operator/enroll/unknown'):
                self.assertEqual(404, self.request(path)['status'])
            with patch.dict(os.environ, {'NEXUS_META_PROBE_ENABLED': '1',
                    'NEXUS_META_VERIFY_TOKEN': 'synthetic-private-token-012345678901234567890'}):
                result = self.request('/webhooks/whatsapp', QUERY_STRING=
                    'hub.mode=subscribe&hub.verify_token=synthetic-private-token-012345678901234567890&hub.challenge=123456')
                self.assertEqual(200, result['status']); self.assertEqual(b'123456', result['body'])
        google.assert_not_called()


if __name__=='__main__':unittest.main()
