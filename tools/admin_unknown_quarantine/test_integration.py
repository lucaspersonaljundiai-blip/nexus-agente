"""OFFLINE proposal contract tests, NOT production integration qualification.

HTTP is a recording double; archive uses private temporary files. Host concrete
classes/session/source verifier are explicit module doubles to isolate wrapper
branches without importing SDKs or opening sockets. These tests do not validate
real session crypto/SQL, deployed host identity, or continuous process exclusion.
"""
import hashlib,json,os,sys,tempfile,threading,types,unittest
from datetime import datetime,timedelta,timezone
from pathlib import Path
from unittest.mock import patch
from authenticated_bridge import AuthenticatedBridge,PrivateArchive,unique_object,NoRedirect
from host_observation import HostObservationApplication,PATH
from close_entrypoint import close_authorized_attempt

NOW=datetime(2026,11,2,22,0,tzinfo=timezone.utc)

class BridgeTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);os.chmod(self.root,0o700)
        self.archive=PrivateArchive(self.root,owner_uid=os.getuid());self.calls=[]
        self.response=dict(id='srv-worker',ownerId='owner',type='background_worker',suspended='suspended')
        def get(url,headers):self.calls.append((url,headers));return dict(self.response)
        self.bridge=AuthenticatedBridge(render_token='TOKEN_SECRET',render_owner='owner',worker_service='srv-worker',web_service='srv-web',web_origin='https://fixture.invalid',operator_cookie='COOKIE_SECRET',archive=self.archive,http_get=get,clock=lambda:NOW)
    def record(self,value):
        raw=json.dumps(value).encode();ref=hashlib.sha256(raw).hexdigest();p=self.root/(ref+'.json');p.write_bytes(raw);p.chmod(0o600);return ref,p
    def test_repr_does_not_expose_credentials(self):
        self.assertNotIn('TOKEN_SECRET',repr(self.bridge));self.assertNotIn('COOKIE_SECRET',repr(self.bridge))
    def test_exact_render_get_and_no_cookie_leak(self):
        result=self.bridge.fetch_service('srv-worker')
        self.assertEqual(result['account_id'],'owner');self.assertEqual(self.calls,[('https://api.render.com/v1/services/srv-worker',{'Authorization':'Bearer TOKEN_SECRET'})])
    def test_wrong_owner_service_type_rejected(self):
        for key,value in [('ownerId','other'),('id','srv-other'),('type','web_service'),('suspended','unknown')]:
            with self.subTest(key=key):
                old=self.response[key];self.response[key]=value
                with self.assertRaises(PermissionError):self.bridge.fetch_service('srv-worker')
                self.response[key]=old
        with self.assertRaises(PermissionError):self.bridge.fetch_service('srv-foreign')
    def test_web_cookie_only_exact_service(self):
        self.response=dict(protocol_version=1,service_id='srv-web',observed_at=NOW.isoformat())
        self.assertEqual(self.bridge.fetch_runtime_state('srv-web')['observed_at'],NOW)
        self.assertEqual(self.calls[-1],('https://fixture.invalid'+PATH,{'Cookie':'COOKIE_SECRET'}))
        self.response['service_id']='srv-other'
        with self.assertRaises(PermissionError):self.bridge.fetch_runtime_state('srv-web')
    def test_archive_hash_and_private_custody(self):
        ref,p=self.record({'kind':'fixture'})
        self.assertEqual(self.archive.read(ref),{'kind':'fixture','sha256':ref})
        p.write_bytes(b'{}')
        with self.assertRaises(PermissionError):self.archive.read(ref)
        ref,p=self.record({'kind':'fixture'});p.chmod(0o644)
        with self.assertRaises(PermissionError):self.archive.read(ref)
        p.chmod(0o600);self.root.chmod(0o755)
        with self.assertRaises(PermissionError):self.archive.read(ref)
    def test_archive_symlink_hardlink_owner_rejected(self):
        ref,p=self.record({'kind':'fixture'});p.rename(self.root/'actual');p.symlink_to('actual')
        with self.assertRaises(OSError):self.archive.read(ref)
        p.unlink();os.link(self.root/'actual',p)
        with self.assertRaises(PermissionError):self.archive.read(ref)
        with self.assertRaises(PermissionError):PrivateArchive(self.root,owner_uid=os.getuid()+1).read(ref)
    def test_archive_envelope_and_duplicate_json_rejected(self):
        ref,p=self.record({'sha256':'forged'})
        with self.assertRaises(PermissionError):self.archive.read(ref)
        with self.assertRaises(ValueError):unique_object([('a',1),('a',2)])
        with self.assertRaises(PermissionError):NoRedirect().redirect_request(None,None,None,None,None,None)
    def test_entrypoint_default_off_without_any_dependencies(self):
        with self.assertRaisesRegex(PermissionError,'disabled'):
            close_authorized_attempt(wiring=None,bridge=None,reconciliation_id='x',expected_owner=None,expected_implementation_sha256=None)

class HostTests(unittest.TestCase):
    def setUp(self):
        # Exact class identity checks exercise these named doubles only.
        class Context:pass
        class Store:
            def load_session_by_digest(self,*args):raise AssertionError('not called by wrapper double')
        class Resolver:
            def __init__(self,store,context):self._load=store.load_session_by_digest;self.context=context
            def __call__(self,environ):return self.context
        class Application:
            def __init__(self):
                self._env={'RENDER_SERVICE_ID':'srv-web'};self._lock=threading.RLock();self._pid=os.getpid();self._closed=False
                self._worker=types.SimpleNamespace(cfg=types.SimpleNamespace(workers=1,threads=2,preload_app=False));self._control=None
            def _snapshot(self):return self._env,'fixture-fingerprint'
            def __call__(self,e,s):s('404 Not Found',[]);return [b'original']
        self.context=Context();self.binding=dict(operator_id='operator',clinic_id='clinic',calendar_id='calendar',expected_google_account='subject')
        for k,v in self.binding.items():setattr(self.context,k,v)
        self.context.expires_at=NOW+timedelta(minutes=1)
        modules={}
        for name,attr,cls in [('operator_supervisor_wsgi','OperatorSupervisorApplication',Application),('google_operator_login_pg','PostgresOperatorLoginStore',Store),('google_oauth_operator_session','GoogleOAuthOperatorSessionResolver',Resolver),('google_oauth_backend_http','OperatorContext',Context)]:
            module=types.ModuleType('nexus_adaptacao.'+name);setattr(module,attr,cls);modules[module.__name__]=module
        modules['nexus_adaptacao']=types.ModuleType('nexus_adaptacao')
        self.module_patch=patch.dict(sys.modules,modules);self.module_patch.start();self.addCleanup(self.module_patch.stop)
        self.pin_patch=patch('verify_runtime62.verify',return_value=True);self.pin_patch.start();self.addCleanup(self.pin_patch.stop)
        self.source_patch=patch('host_observation.inspect.getfile',return_value='/synthetic-pinned-source/nexus_integrado/nexus_adaptacao/operator_supervisor_wsgi.py');self.source_patch.start();self.addCleanup(self.source_patch.stop)
        self.app=Application();store=Store();self.store=store;self.resolver=Resolver(store,self.context)
        self.host=HostObservationApplication(application=self.app,session_store=store,resolver=self.resolver,service_id='srv-web',expected_binding=self.binding,source_root='/synthetic-pinned-source',clock=lambda:NOW)
        self.env={'REQUEST_METHOD':'GET','QUERY_STRING':'','PATH_INFO':PATH}
    def test_default_gates_off_and_no_control(self):
        r=self.host.observe(self.env)
        self.assertFalse(r['supervisor_enabled']);self.assertFalse(r['supervisor_running']);self.assertFalse(r['refresh_enabled']);self.assertFalse(r['cancel_enabled']);self.assertFalse(r['reschedule_enabled'])
        self.assertNotIn('fence_state',r);self.assertNotIn('create_enabled',r)
    def test_foreign_binding_and_expired_session_rejected(self):
        self.context.clinic_id='other'
        with self.assertRaises(PermissionError):self.host.observe(self.env)
        self.context.clinic_id='clinic';self.context.expires_at=NOW
        with self.assertRaises(PermissionError):self.host.observe(self.env)
    def test_host_starting_running_and_config_transition(self):
        self.app._control=types.SimpleNamespace(_lock=threading.RLock(),_pid=os.getpid(),_closed=False,_worker_ready=True,_host=None,_starting=True)
        self.app._fingerprint='fixture-fingerprint'
        self.assertTrue(self.host.observe(self.env)['supervisor_running'])
        self.app._control._starting=False;self.app._control._host=object()
        self.assertTrue(self.host.observe(self.env)['supervisor_running'])
        self.app._fingerprint='stale'
        with self.assertRaises(PermissionError):self.host.observe(self.env)
    def test_changed_service_and_wrong_loaded_source_rejected(self):
        self.app._env['RENDER_SERVICE_ID']='srv-other'
        with self.assertRaises(PermissionError):self.host.observe(self.env)
        self.app._env['RENDER_SERVICE_ID']='srv-web'
        with patch('host_observation.inspect.getfile',return_value='/different/operator_supervisor_wsgi.py'):
            with self.assertRaisesRegex(PermissionError,'Loaded runtime'):
                HostObservationApplication(application=self.app,session_store=self.store,resolver=self.resolver,service_id='srv-web',expected_binding=self.binding,source_root='/synthetic-pinned-source',clock=lambda:NOW)
    def test_supervisor_gate_reported_not_inferred_from_running(self):
        self.app._env['NEXUS_OPERATOR_SUPERVISOR_ENABLED']='1'
        r=self.host.observe(self.env)
        self.assertTrue(r['supervisor_enabled']);self.assertFalse(r['supervisor_running'])
        self.app._env['NEXUS_OPERATOR_SUPERVISOR_ENABLED']='0'
        self.assertFalse(self.host.observe(self.env)['supervisor_enabled'])
        self.app._env['NEXUS_OPERATOR_SUPERVISOR_ENABLED']='false'
        with self.assertRaises(PermissionError):self.host.observe(self.env)
    def test_flags_and_invalid_gate(self):
        for key in ('REFRESH','CANCEL','RESCHEDULE'):
            self.app._env['NEXUS_OPERATOR_PILOT_'+key+'_ENABLED']='1'
            self.assertTrue(self.host.observe(self.env)[key.lower()+'_enabled'])
        self.app._env['NEXUS_OPERATOR_PILOT_REFRESH_ENABLED']='true'
        with self.assertRaises(PermissionError):self.host.observe(self.env)
    def test_closed_wrong_process_or_worker_rejected(self):
        self.app._closed=True
        with self.assertRaises(PermissionError):self.host.observe(self.env)
        self.app._closed=False;self.app._pid=-1
        with self.assertRaises(PermissionError):self.host.observe(self.env)
        self.app._pid=os.getpid();self.app._worker.cfg.workers=2
        with self.assertRaises(PermissionError):self.host.observe(self.env)
    def test_wsgi_denial_sanitized_and_path_delegation(self):
        out={}
        def start(status,headers):out.update(status=status,headers=dict(headers))
        result=self.host(dict(self.env,REQUEST_METHOD='POST'),start)
        self.assertEqual(out['status'],'403 Forbidden');self.assertEqual(out['headers']['Cache-Control'],'no-store')
        self.assertEqual(json.loads(result[0]),{'error':'operator_observation_unavailable'})
        self.assertEqual(self.host(dict(self.env,PATH_INFO='/other'),start),[b'original'])

if __name__=='__main__':unittest.main(verbosity=2)
