"""Lazy WRITE host dispatch/cache contracts with fake certificate fetch/apps.

No network/DB/provider; exact host bodies are AST-selected as in routing tests.
"""
from datetime import timedelta
import json
import unittest
from unittest.mock import Mock,patch
from nexus_adaptacao import google_integration_runtime as gi
from nexus_adaptacao.google_write_enrollment_runtime import GoogleWriteEnrollmentRuntime
from nexus_adaptacao.google_write_enrollment_http import PAGE,CALLBACK,WRITE_ENROLLMENT_ROUTES
import test_google_write_enrollment_http as http_fixture
import test_identification_host_routing as host_fixture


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
        host=host_fixture.boundary()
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
        host=host_fixture.boundary()
        for path,method in WRITE_ENROLLMENT_ROUTES.items():
            env={'PATH_INFO':path,'REQUEST_METHOD':method};output=Mock();sentinel=[b'fixture']
            forwarded=Mock(return_value=sentinel)
            with patch.object(gi,'application',forwarded):self.assertIs(sentinel,host(env,output))
            forwarded.assert_called_once_with(env,output)


if __name__=='__main__':unittest.main()
