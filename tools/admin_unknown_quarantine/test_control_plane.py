"""Recording doubles only: no Render calls, credentials, grants or sockets."""
import json,unittest,types,sys
from unittest.mock import patch
from control_plane import RenderControlPlane,COMMAND,MANIFEST,FLAGS

class ControlPlaneTests(unittest.TestCase):
    def setUp(self):
        self.calls=[];self.owner='owner'
        class Permit:
            def __init__(self):self.seen=[]
            def execute(self,digest,send):self.seen.append(digest);return send()
        self.Permit=Permit
        module=types.ModuleType('pipeline_ledger');module.ActionPermit=Permit
        guard=patch.dict(sys.modules,{'pipeline_ledger':module});guard.start();self.addCleanup(guard.stop)
        def transport(method,path,body,token,statuses):
            self.calls.append((method,path,body,token,statuses))
            if method=='GET' and '/deploys/' not in path:
                service=path.split('/')[-1]
                return dict(id=service,ownerId=self.owner,type='web_service' if service=='srv-web' else 'background_worker')
            if method=='GET':return dict(id='dep-one',status='live',commit={'id':'a'*40})
            return {}
        self.client=RenderControlPlane(token='SECRET',owner='owner',web='srv-web',worker='srv-worker',candidate_commit='a'*40,approved_python_executable='/fixture/python',transport=transport)
    def test_default_off_zero_calls(self):
        with self.assertRaises(PermissionError):self.client.apply({'action':'resume','service':'srv-worker'})
        self.assertEqual(self.calls,[])
    def test_no_capability_rejects_before_mutation(self):
        with self.assertRaises(PermissionError):
            self.client.apply({'action':'resume','service':'srv-worker'},execute=True,capability=True)
        self.assertEqual([c[0] for c in self.calls],['GET'])
    def test_strict_keys_service_and_values(self):
        for a in [dict(action='resume',service='srv-foreign'),dict(action='resume',service='srv-web',extra=1),dict(action='set_env_single',service='srv-web',key='SECRET',value='x'),dict(action='set_env_single',service='srv-web',key=next(iter(FLAGS)),value='true'),dict(action='set_env_single',service='srv-worker',key='NEXUS_OPERATOR_PILOT_RUN_ID',value='run'),dict(action='deploy',service='srv-web',commitId='b'*40),dict(action='patch_worker_start',service='srv-web',startCommand=COMMAND)]:
            with self.subTest(a=a):
                with self.assertRaises(PermissionError):self.client.plan(a)
        self.assertEqual(self.calls,[])
    def test_exact_patch_and_deploy_bodies(self):
        p=self.client.plan(dict(action='patch_worker_start',service='srv-worker',startCommand=COMMAND))
        self.assertEqual(json.loads(p.body_json),{'serviceDetails':{'envSpecificDetails':{'startCommand':COMMAND}}})
        p=self.client.plan(dict(action='deploy',service='srv-worker',commitId='a'*40))
        self.assertEqual(json.loads(p.body_json),{'commitId':'a'*40,'clearCache':'do_not_clear'})
        self.assertEqual(p.expected,(201,202))
    def test_manifest_metadata_only(self):
        value=dict(run_id='fixture-run',custodian_nonce='b'*64,approved_by='fixture',code_hash='f712fd84d5c47c5c2f1410e14aa8078bd9b2d31cf5cf702591d1ea2d095057c1',deployment_ref='fixture',python_executable='/fixture/python')
        a=dict(action='set_env_single',service='srv-worker',key=MANIFEST,value=json.dumps(value))
        self.assertEqual(self.client.plan(a).method,'PUT')
        value['token']='secret';a['value']=json.dumps(value)
        with self.assertRaises(PermissionError):self.client.plan(a)
    def test_mock_boundary_consumes_exact_digest_once_before_send(self):
        a=dict(action='suspend',service='srv-worker');cap=self.Permit()
        self.client.apply(a,execute=True,capability=cap)
        self.assertEqual(cap.seen,[self.client.plan(a).digest]);self.assertEqual([c[0] for c in self.calls],['GET','POST'])
        self.assertEqual(self.calls[-1][4],(202,))
    def test_wrong_owner_prevents_consume_and_send(self):
        self.owner='foreign';cap=self.Permit()
        with self.assertRaises(PermissionError):self.client.apply(dict(action='resume',service='srv-worker'),execute=True,capability=cap)
        self.assertEqual(cap.seen,[]);self.assertEqual([c[0] for c in self.calls],['GET'])
    def test_poll_commit_identity_and_secret_repr(self):
        self.assertEqual(self.client.poll_deploy('srv-web','dep-one')['status'],'live')
        self.assertNotIn('SECRET',repr(self.client))
        self.assertTrue(all('Cookie' not in str(c) for c in self.calls))
    def test_no_retry_on_transport_failure(self):
        original=self.client._transport
        def failed(*args):
            if args[0]=='GET':return original(*args)
            self.calls.append(args);raise TimeoutError('uncertain')
        self.client._transport=failed
        with self.assertRaises(TimeoutError):self.client.apply(dict(action='resume',service='srv-worker'),execute=True,capability=self.Permit())
        self.assertEqual([c[0] for c in self.calls],['GET','POST'])

if __name__=='__main__':unittest.main(verbosity=2)
