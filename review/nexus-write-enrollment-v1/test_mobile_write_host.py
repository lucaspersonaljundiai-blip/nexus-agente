import ast,json,unittest
from test_mobile_read_host import fixture,request,TREE,SOURCE
ROUTES={'/operator/calendar/write':'GET','/operator/calendar/write/script':'GET','/operator/calendar/write/session':'POST','/operator/calendar/write/start':'POST','/operator/calendar/write/callback':'GET'}
def setup():
 s,e,c=fixture();s['WRITE_ENROLLMENT_ROUTES']=ROUTES;s['CEREMONY_ROUTES']=set();s['IDENTIFICATION_ROUTES']=set();s['DSN']='restricted-dsn'
 assignments=[n for n in TREE.body if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='PUBLIC_ROUTES' for t in n.targets)]
 exec(compile(ast.Module(body=assignments,type_ignores=[]),str(SOURCE),'exec'),s)
 s['_configuration']=lambda env,dsn:({tuple(json.loads(e['NEXUS_GOOGLE_BINDINGS_JSON'])[0]):object()},None,None,None)
 e['NEXUS_GOOGLE_WRITE_ENROLLMENT_ENABLED']='1';return s,e,c
class WriteWiring(unittest.TestCase):
 def test_all_real_routes_default_off(self):
  for flag in [None,'','0','true','2']:
   for path,method in ROUTES.items():
    s,e,c=setup();e['NEXUS_GOOGLE_WRITE_ENROLLMENT_ENABLED']=flag
    self.assertEqual(request(s,PATH_INFO=path,REQUEST_METHOD=method),'404 Not Found');self.assertFalse(c)
 def test_all_routes_dispatch_with_exact_mapping(self):
  for path,method in ROUTES.items():
   s,e,c=setup();self.assertEqual(request(s,PATH_INFO=path,REQUEST_METHOD=method),'200 OK');self.assertEqual(len(c),1)
 def test_binding_mismatch_and_invalid_config_fail(self):
  for factory in [lambda *a:({('other','clinic','test','subject'):None},None,None,None),lambda *a:(_ for _ in ()).throw(ValueError())]:
   s,e,c=setup();s['_configuration']=factory
   self.assertEqual(request(s,PATH_INFO='/operator/calendar/write'),'503 Service Unavailable');self.assertFalse(c)
 def test_calendar_binding_and_dsn_rejected(self):
  for kind in ['calendar','dsn','empty']:
   s,e,c=setup()
   if kind=='calendar':e['NEXUS_GOOGLE_TEST_CALENDAR_ID']='wrong'
   elif kind=='dsn':s['scoped_database']=lambda:False
   else:e['NEXUS_GOOGLE_BINDINGS_JSON']='[]'
   self.assertEqual(request(s,PATH_INFO='/operator/calendar/write'),'503 Service Unavailable');self.assertFalse(c)
 def test_external_origin_and_unrelated_routes(self):
  for extra in [{'HTTP_HOST':'evil.invalid'},{'wsgi.url_scheme':'http'}]:
   s,e,c=setup();self.assertEqual(request(s,PATH_INFO='/operator/calendar/write',**extra),'400 Bad Request');self.assertFalse(c)
  s,e,c=setup();self.assertEqual(request(s,PATH_INFO='/operator/calendar/create'),'404 Not Found');self.assertFalse(c)
if __name__=='__main__':unittest.main()
