"""Credential-free smoke, including actual loopback HTTP; no external network."""
import http.client
import json
import os
from pathlib import Path
import subprocess
import sys
from threading import Thread
import unittest
from unittest.mock import patch
from wsgiref.simple_server import make_server,WSGIRequestHandler

from nexus_adaptacao.google_operator_smoke_wsgi import application

SHA='a'*40


class QuietHandler(WSGIRequestHandler):
    def log_message(self,*args):pass  # Never log query/cookie fixture material.


class OperatorSmokeTests(unittest.TestCase):
    def call(self,path='/healthz',method='GET',**extra):
        result={}
        def start(status,headers):result.update(status=status,headers=dict(headers))
        env={'PATH_INFO':path,'REQUEST_METHOD':method}|extra
        result['raw']=b''.join(application(env,start))
        result['body']=json.loads(result['raw']) if result['raw'] else None
        return result

    def test_health_commit_and_disabled_state(self):
        with patch.dict(os.environ,{'RENDER_GIT_COMMIT':SHA,'NEXUS_OPERATOR_SMOKE_MODE':'off'},clear=True):
            result=self.call()
        self.assertEqual('200 OK',result['status']);self.assertEqual(SHA,result['body']['commit'])
        self.assertFalse(result['body']['login_enabled']);self.assertFalse(result['body']['calendar_enabled'])
        self.assertFalse(result['body']['production_ready'])

    def test_missing_commit_is_unknown_not_fabricated(self):
        with patch.dict(os.environ,{},clear=True):result=self.call()
        self.assertEqual('200 OK',result['status']);self.assertEqual('unavailable',result['body']['commit'])

    def test_invalid_metadata_is_not_echoed(self):
        for value in ('SECRET_TOKEN',SHA+'\n',SHA.upper(),'https://secret.invalid'):
            with self.subTest(value=value),patch.dict(os.environ,{'RENDER_GIT_COMMIT':value},clear=True):
                result=self.call()
                self.assertEqual('unavailable',result['body']['commit'])
                self.assertNotIn(value.encode(),result['raw'])

    def test_activation_attempt_never_enables_and_fails_health(self):
        for value in ('on','true','1','OFF',''):
            with self.subTest(value=value),patch.dict(os.environ,{'NEXUS_OPERATOR_SMOKE_MODE':value},clear=True):
                result=self.call()
                self.assertEqual('503 Service Unavailable',result['status'])
                self.assertFalse(result['body']['login_enabled'])

    def test_identity_routes_always_closed_for_any_method(self):
        for path in ('/operator/login','/operator/login/start','/operator/login/callback',
                     '/operator/callback','/oauth/google/start','/oauth/google/callback'):
            for method in ('GET','POST','DELETE'):
                with self.subTest(path=path,method=method):
                    self.assertEqual('503 Service Unavailable',self.call(path,method)['status'])

    def test_unknown_routes_404_and_no_input_reflection(self):
        for path in ('/SECRET_PATH','/healthz/','//healthz','/operator/login/extra'):
            result=self.call(path,QUERY_STRING='code=SECRET_CODE',HTTP_COOKIE='SECRET_COOKIE',
                             HTTP_AUTHORIZATION='Bearer SECRET_TOKEN')
            self.assertEqual('404 Not Found',result['status'])
            self.assertNotIn(b'SECRET',result['raw'])

    def test_query_never_reflected_in_health_or_callback(self):
        for path in ('/healthz','/operator/login/callback'):
            result=self.call(path,QUERY_STRING='code=SECRET_CODE&state=SECRET_STATE')
            self.assertNotIn(b'SECRET',result['raw'])
            self.assertEqual('no-store',result['headers']['Cache-Control'])
            self.assertEqual('no-referrer',result['headers']['Referrer-Policy'])

    def test_health_methods(self):
        self.assertEqual(b'',self.call(method='HEAD')['raw'])
        self.assertEqual('405 Method Not Allowed',self.call(method='POST')['status'])

    def test_transport_exception_propagates_without_response_retry(self):
        for path in ('/healthz','/operator/login/callback','/unknown'):
            calls=[];failure=BrokenPipeError('fixture')
            def broken(status,headers):calls.append(status);raise failure
            with self.assertRaises(BrokenPipeError) as got:
                application({'PATH_INFO':path,'REQUEST_METHOD':'GET'},broken)
            self.assertIs(failure,got.exception);self.assertEqual(1,len(calls))

    def test_actual_loopback_http_health_closed_callback_and_404(self):
        # Process isolation avoids inherited socket mocks from unrelated offline
        # fixtures. Never remove/disable their safety patches in this process.
        root=Path(__file__).resolve().parents[1]
        env=dict(os.environ,PYTHONPATH=str(root/'tests')+os.pathsep+str(root))
        result=subprocess.run([sys.executable,'-c',
            'from test_google_operator_smoke_wsgi import OperatorSmokeTests; '
            'OperatorSmokeTests()._real_loopback_probe()'],
            cwd=root,env=env,capture_output=True,text=True,timeout=15)
        self.assertEqual(0,result.returncode,result.stderr)

    def _real_loopback_probe(self):
        # Real TCP/HTTP only at loopback ephemeral port; no provider/DB/credential.
        with patch.dict(os.environ,{'RENDER_GIT_COMMIT':SHA,'NEXUS_OPERATOR_SMOKE_MODE':'off'},clear=True):
            server=make_server('127.0.0.1',0,application,handler_class=QuietHandler)
            thread=Thread(target=server.serve_forever,daemon=True);thread.start()
            try:
                for path,expected in (('/healthz',200),('/operator/login',503),
                        ('/operator/login/callback?code=SECRET_FIXTURE',503),('/unknown',404)):
                    connection=http.client.HTTPConnection('127.0.0.1',server.server_port,timeout=3)
                    try:
                        connection.request('GET',path)
                        response=connection.getresponse();body=response.read()
                        self.assertEqual(expected,response.status)
                        self.assertNotIn(b'SECRET_FIXTURE',body)
                        self.assertEqual('no-store',response.getheader('Cache-Control'))
                        if path=='/healthz':self.assertEqual(SHA,json.loads(body)['commit'])
                    finally:connection.close()
            finally:
                server.shutdown();server.server_close();thread.join(timeout=3)
                self.assertFalse(thread.is_alive())


if __name__=='__main__':unittest.main()
