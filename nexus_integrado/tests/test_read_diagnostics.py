import json, unittest
from datetime import datetime,timedelta,timezone
from types import SimpleNamespace
from nexus_adaptacao.google_oauth_backend_http import GoogleOAuthBackend,OperatorContext
from nexus_adaptacao.google_oauth_readonly_preflight import GoogleOAuthReadOnlyPreflight
from nexus_adaptacao.google_read_consent_ui import ReadConsentUI,PAGE

NOW=datetime(2026,1,1,tzinfo=timezone.utc)
class Storage:
 def __init__(self):self.issued=0;self.puts=0;self.fail_put=False;self.available=True
 def issue_preflight(self,**kw):self.issued+=1
 def consume_preflight(self,**kw):return True
 def binding_available(self,c):return self.available
 def put(self,*a):
  self.puts+=1
  if self.fail_put:raise PermissionError('synthetic private error')

def fixture():
 s=Storage();o=GoogleOAuthBackend.__new__(GoogleOAuthBackend)
 o.enabled=True;o.identity_profile_enabled=True;o.origin='https://nexus.invalid';o.callback_path='/oauth/google/callback';o.clock=lambda:NOW
 c=OperatorContext('s'*32,'operator','clinic','test-calendar','subject','c'*32,NOW+timedelta(minutes=15))
 o.resolve_operator=lambda e:c
 o.identity_verifier=SimpleNamespace(allowlist={('operator','clinic','test-calendar','subject')})
 o.preflight=GoogleOAuthReadOnlyPreflight(client_id='synthetic.apps.googleusercontent.com',redirect_uri=o.origin+o.callback_path,allowed_calendars_by_clinic={'clinic':('test-calendar',)},state_store=s,identity_profile_enabled=True)
 o.intents=s
 return o,s

def request(app,path,method='GET',**extra):
 e={'PATH_INFO':path,'REQUEST_METHOD':method,'wsgi.url_scheme':'https','HTTP_HOST':'nexus.invalid','HTTP_ORIGIN':'https://nexus.invalid','HTTP_X_NEXUS_READ_UI':'1','HTTP_X_CSRF_TOKEN':'c'*32};e.update(extra)
 out=[];body=app(e,lambda status,headers:out.append(status));return out[0],json.loads(b''.join(body))

class Tests(unittest.TestCase):
 def test_status_ok_does_not_prove_identity_binding(self):
  o,s=fixture();o.identity_verifier.allowlist=set()
  self.assertEqual(request(o,'/oauth/google/status')[0],'200 OK')
  self.assertEqual(request(ReadConsentUI(o),PAGE+'/session','POST')[0],'401 Unauthorized')
  self.assertEqual(s.issued,0)
 def test_session_request_does_not_create_intent(self):
  o,s=fixture();self.assertEqual(request(ReadConsentUI(o),PAGE+'/session','POST')[0],'200 OK');self.assertEqual(s.issued,0);self.assertEqual(s.puts,0)
 def test_failed_put_can_leave_preflight(self):
  o,s=fixture();s.fail_put=True
  status,body=request(ReadConsentUI(o),PAGE+'/start','POST')
  self.assertEqual(status,'503 Service Unavailable');self.assertEqual(body['error'],'start_unavailable');self.assertEqual(s.issued,1);self.assertEqual(s.puts,1);self.assertNotIn('private',str(body))
 def test_lock_blocks_without_new_intent(self):
  o,s=fixture();s.available=False
  self.assertEqual(request(ReadConsentUI(o),PAGE+'/start','POST')[0],'409 Conflict');self.assertEqual(s.issued,0)
 def test_missing_origin_blocks_without_intent(self):
  o,s=fixture();self.assertEqual(request(ReadConsentUI(o),PAGE+'/start','POST',HTTP_ORIGIN=None)[0],'403 Forbidden');self.assertEqual(s.issued,0)
 def test_csrf_rejected_without_intent(self):
  o,s=fixture();self.assertEqual(request(ReadConsentUI(o),PAGE+'/start','POST',HTTP_X_CSRF_TOKEN='bad')[0],'403 Forbidden');self.assertEqual(s.issued,0)
 def test_success_redirect_no_real_google(self):
  o,s=fixture();status,body=request(ReadConsentUI(o),PAGE+'/start','POST');self.assertEqual(status,'200 OK');self.assertTrue(body['redirect'].startswith('https://accounts.google.com/o/oauth2/v2/auth?'));self.assertEqual(s.issued,1)
if __name__=='__main__':unittest.main()
