"""Offline isolated mobile-host wiring tests; no real DB/provider proof."""
import ast,json,os,types,unittest
from pathlib import Path
from unittest.mock import patch,Mock
SOURCE=Path(__file__).resolve().parents[1]/'nexus_adaptacao'/'mobile_calendar_auth_wsgi.py'
TREE=ast.parse(SOURCE.read_text())
# Execute actual host functions against synthetic dependencies, excluding module
# imports/startup I/O. Full runtime integration must be checked separately.
NAMES={'read_enabled','build_mobile_reader','application'}
CODE=compile(ast.Module(body=[n for n in TREE.body if isinstance(n,ast.FunctionDef) and n.name in NAMES],type_ignores=[]),str(SOURCE),'exec')

def fixture(enabled='1'):
 env={'NEXUS_GOOGLE_MOBILE_READ_CHECK_ENABLED':enabled,'RENDER_EXTERNAL_HOSTNAME':'nexus.invalid','NEXUS_GOOGLE_ORIGIN':'https://nexus.invalid','NEXUS_GOOGLE_TEST_CALENDAR_ID':'test','NEXUS_GOOGLE_BINDINGS_JSON':json.dumps([['operator','clinic','test','subject']])}
 calls=[]
 def reply(start,status,body,*args):start(status,[]);return [json.dumps(body).encode()]
 def runtime(e,start):calls.append(e);return reply(start,'200 OK',{'synthetic_dispatch':True})
 scope={'__package__':'fixture','os':types.SimpleNamespace(environ=env),'json':json,'READ_SETTING':'NEXUS_GOOGLE_MOBILE_READ_CHECK_ENABLED','READ_CHECK':'/operator/calendar/read/check','PUBLIC_ROUTES':{'/operator/calendar/read/check'},'CONSENT_ROUTES':set(),'WRITE_ENROLLMENT_ROUTES':set(),'PAGE':'/operator/enroll','_reply':reply,'scoped_database':lambda:True,'runtime':runtime}
 exec(CODE,scope);return scope,env,calls

def request(s,**kw):
 e={'PATH_INFO':s['READ_CHECK'],'REQUEST_METHOD':'POST','HTTP_HOST':'nexus.invalid','wsgi.url_scheme':'https'};e.update(kw);out=[];s['application'](e,lambda st,h:out.append(st));return out[0]
class Tests(unittest.TestCase):
 def test_off_and_invalid_gates(self):
  for flag in ['','0','true','2',None]:
   s,e,c=fixture(flag);self.assertEqual(request(s),'404 Not Found');self.assertFalse(c)
 def test_enabled_dispatches_only_guarded_route(self):
  s,e,c=fixture();self.assertEqual(request(s),'200 OK');self.assertEqual(len(c),1)
 def test_foreign_host_and_http_rejected(self):
  for extra in [{'HTTP_HOST':'evil.invalid'},{'wsgi.url_scheme':'http'}]:
   s,e,c=fixture();self.assertEqual(request(s,**extra),'400 Bad Request');self.assertFalse(c)
 def test_missing_binding_rejected(self):
  s,e,c=fixture();e['NEXUS_GOOGLE_BINDINGS_JSON']='[]';self.assertEqual(request(s),'503 Service Unavailable');self.assertFalse(c)
 def test_wrong_calendar_rejected(self):
  s,e,c=fixture();e['NEXUS_GOOGLE_TEST_CALENDAR_ID']='other';self.assertEqual(request(s),'503 Service Unavailable');self.assertFalse(c)
 def test_runtime_dsn_guard(self):
  s,e,c=fixture();s['scoped_database']=lambda:False;self.assertEqual(request(s),'503 Service Unavailable');self.assertFalse(c)
 def test_factory_reuses_existing_host_no_refresh_and_gate_before_page(self):
  s,e,c=fixture();builder=Mock(return_value='reader');transport=Mock(return_value={})
  host=types.ModuleType('fixture.google_host_read_reader');host.build_host_reader=builder
  read=types.ModuleType('fixture.google_readonly');read._http_get_json=transport
  with patch.dict('sys.modules',{'fixture.google_host_read_reader':host,'fixture.google_readonly':read}):
   oauth=object();self.assertEqual(s['build_mobile_reader'](oauth),'reader');self.assertFalse(transport.called)
   args=builder.call_args.kwargs;self.assertIs(args['oauth'],oauth);self.assertEqual(set(args),{'oauth','page_loader','enabled'})
   e[s['READ_SETTING']]='0'
   with self.assertRaises(PermissionError):args['page_loader']('synthetic',{})
   self.assertFalse(transport.called)
   with self.assertRaises(PermissionError):s['build_mobile_reader'](oauth)
 def test_refresh_flag_uses_guarded_refresh_factory(self):
  s,e,c=fixture();e['NEXUS_GOOGLE_READ_REFRESH_ENABLED']='1'
  host=types.ModuleType('fixture.google_host_read_reader');host.build_host_reader=Mock()
  read=types.ModuleType('fixture.google_readonly');read._http_get_json=Mock()
  refresh=types.ModuleType('fixture.mobile_read_refresh');refresh.build_refresh_reader=Mock(return_value='refresh-reader')
  with patch.dict('sys.modules',{'fixture.google_host_read_reader':host,'fixture.google_readonly':read,'fixture.mobile_read_refresh':refresh}):
   oauth=object();self.assertEqual(s['build_mobile_reader'](oauth),'refresh-reader')
   refresh.build_refresh_reader.assert_called_once_with(oauth,env=e)
   self.assertFalse(host.build_host_reader.called);self.assertFalse(read._http_get_json.called)
 def test_route_and_runtime_wiring_static(self):
  source=SOURCE.read_text();self.assertIn('read_reader_factory=build_mobile_reader, manual_read_check=read_enabled()',source)
  self.assertNotIn('OperatorSupervisorApplication',source);self.assertNotIn('read_refresher=',source)
if __name__=='__main__':unittest.main()

