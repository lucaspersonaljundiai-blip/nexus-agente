"""Exercise exact host functions without executing unrelated startup hooks.

AST selects the unchanged function bodies/constants, not a reimplementation.
This is routing coverage, NOT a whole-host import or deployed service proof.
"""
import ast
import hashlib
import json
import logging
import os
from pathlib import Path
import unittest
from unittest.mock import Mock, patch
from nexus_adaptacao import google_integration_runtime as runtime
import test_google_identification_runtime as fixtures

SOURCE = Path(__file__).parents[1]/'nexus_adaptacao/meta_webhook_wsgi.py'
OLD = '    from .google_integration_runtime import ROUTES, application as google_application\n    if environ.get("PATH_INFO") in ROUTES:'
NEW = '    from .google_integration_runtime import ROUTES, IDENTIFICATION_ROUTES, CEREMONY_ROUTES, CALENDAR_HANDOFF_ROUTES, WRITE_ENROLLMENT_ROUTES, application as google_application\n    if environ.get("PATH_INFO") in ROUTES or environ.get("PATH_INFO") in IDENTIFICATION_ROUTES or environ.get("PATH_INFO") in CEREMONY_ROUTES or environ.get("PATH_INFO") in CALENDAR_HANDOFF_ROUTES or environ.get("PATH_INFO") in WRITE_ENROLLMENT_ROUTES:'

def boundary():
    nodes=[]
    for node in ast.parse(SOURCE.read_text()).body:
        if isinstance(node,ast.FunctionDef) and node.name in ('_answer','application'):
            nodes.append(node)
        elif isinstance(node,ast.Assign) and any(isinstance(t,ast.Name) and t.id in
                ('PATH','HEALTH_PATH','MAX_BODY','_COMMON') for t in node.targets):
            nodes.append(node)
    ns={'__package__':'nexus_adaptacao','os':os,'json':json,'logging':logging}
    exec(compile(ast.Module(body=nodes,type_ignores=[]),str(SOURCE),'exec'),ns)
    return ns['application']

class IdentificationHostRoutingTests(unittest.TestCase):
    def setUp(self):self.app=boundary()
    def request(self,path,method='GET',query=''):
        result={}
        def output(status,headers):result.update(status=int(status.split()[0]),headers=headers)
        result['body']=b''.join(self.app({'PATH_INFO':path,'REQUEST_METHOD':method,'QUERY_STRING':query},output))
        return result
    def test_only_two_lines_change_from_verified_remote_host(self):
        src=SOURCE.read_text();self.assertEqual(1,src.count(NEW));old=src.replace(NEW,OLD)
        data=old.encode();digest=hashlib.sha1(b'blob '+str(len(data)).encode()+b'\0'+data).hexdigest()
        self.assertEqual('ef2dfac033774d897363e7dce5343513b8ff13b0',digest)
    def test_three_routes_default_closed_no_provider_or_builder(self):
        fetch=Mock(side_effect=AssertionError('No network'));build=Mock(side_effect=AssertionError('No composition'))
        app=runtime.GoogleIntegrationRuntime({},cert_fetch=fetch,builder=build)
        with patch.object(runtime,'application',app):
            for path in runtime.IDENTIFICATION_ROUTES:
                r=self.request(path,query='code=do-not-reflect&state=do-not-reflect')
                self.assertEqual(503,r['status']);body=json.loads(r['body'])
                self.assertFalse(body['administrator_authorized']);self.assertFalse(body['operator_authenticated'])
                self.assertNotIn(b'do-not-reflect',r['body']);self.assertNotIn('Set-Cookie',dict(r['headers']))
        fetch.assert_not_called();build.assert_not_called()
    def test_existing_six_routes_forward_identical_environ_and_output(self):
        for path,method in runtime.ROUTES.items():
            env={'PATH_INFO':path,'REQUEST_METHOD':method};output=Mock();sentinel=[b'old-route']
            forwarded=Mock(return_value=sentinel)
            with patch.object(runtime,'application',forwarded):
                self.assertIs(sentinel,self.app(env,output))
            forwarded.assert_called_once_with(env,output)
    def test_liveness_webhook_and_unmatched_paths_unchanged(self):
        with patch.dict(os.environ,{},clear=True),patch.object(runtime,'application',Mock(side_effect=AssertionError('No Google route'))):
            for path,method,query,status,body in (
                ('/healthz','GET','',200,b'alive'),('/healthz','HEAD','',200,b''),
                ('/healthz','POST','',405,b'method_not_allowed'),('/healthz','GET','x=1',400,b'bad_request'),
                ('/webhooks/whatsapp','POST','',503,b'disabled'),('/operator/identify/','GET','',404,b'not_found'),
                ('/operator/identify/approve','POST','',404,b'not_found')):
                r=self.request(path,method,query);self.assertEqual((status,body),(r['status'],r['body']))
    def test_output_exception_propagates_once(self):
        app=runtime.GoogleIntegrationRuntime({});output=Mock(side_effect=BrokenPipeError('transport'))
        with patch.object(runtime,'application',app),self.assertRaises(BrokenPipeError):
            self.app({'PATH_INFO':'/operator/identify'},output)
        output.assert_called_once()
    def test_injected_fixture_chain_reaches_private_intake_no_grant(self):
        fixtures.IdentificationRuntimeTests.setUpClass()
        f=fixtures.IdentificationRuntimeTests();f.setUp();self.addCleanup(f.doCleanups)
        app=f.mount(f.build(enabled=True));f.h.app=self.app
        with patch.object(runtime,'application',app):
            started=f.h.start();db=f.pg.use(f.sink_steps());response=f.h.finish(started)
            self.assertEqual(200,response['status']);self.assertEqual(1,db.commits)
            self.assertEqual('awaiting_private_supervisor_review',response['body']['state'])
            self.assertFalse(response['body']['administrator_authorized'])
            self.assertFalse(response['body']['operator_authenticated'])
            self.assertEqual(403,f.h.finish(started)['status'])
        self.assertEqual(1,len(f.h.f.f.exchange_calls));self.assertEqual(1,f.pg.calls)
    def test_global_application_still_has_no_identification(self):
        self.assertIsNone(runtime.application.identification)

if __name__=='__main__':unittest.main()
