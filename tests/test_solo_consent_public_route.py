import io,os,sys,unittest,json
from datetime import datetime,timedelta,timezone
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'nexus_integrado'))
from nexus_adaptacao import test_inbound_public_wsgi as route
class PublicRoute(unittest.TestCase):
    def test_default_retains_inbox_handler(self):
        with patch.dict(os.environ,{},clear=True),patch.object(route,'receive',return_value=[b'inbox']) as receive:
            self.assertEqual(route.application({'PATH_INFO':route.PATH,'REQUEST_METHOD':'POST'},lambda *x:None),[b'inbox']);receive.assert_called_once()
    def test_calendar_environment_refused(self):
        statuses=[]
        with patch.dict(os.environ,{'NEXUS_GOOGLE_CLIENT_ID':'fixture'},clear=True),patch.object(route,'receive') as receive:
            route.application({'PATH_INFO':route.PATH},lambda s,h:statuses.append(s));receive.assert_not_called()
        self.assertEqual(statuses,['503 Service Unavailable'])
    def test_explicit_mode_has_no_fallback_when_signature_invalid(self):
        statuses=[];e={'PATH_INFO':route.PATH,'REQUEST_METHOD':'POST','CONTENT_TYPE':'application/json','CONTENT_LENGTH':'2','wsgi.input':io.BytesIO(b'{}')}
        now=datetime.now(timezone.utc)
        env={'NEXUS_META_RUNTIME_PASSWORD':'p'*44,route.consent.ENABLE:'1','NEXUS_FAMILY_CONSENT_PROFILE':'solo-current-v1',route.consent.OPEN:(now-timedelta(minutes=1)).isoformat(),route.consent.CLOSE:(now+timedelta(minutes=5)).isoformat(),'NEXUS_META_TEST_PHONE_NUMBER_ID':route.consent.PHONE,'NEXUS_META_CLINIC_PHONE_IDS_JSON':json.dumps({route.consent.CLINIC:route.consent.PHONE}),'NEXUS_META_EVENT_DIGEST_KEY':'k'*32,'NEXUS_META_APP_SECRET':'s'*32}
        with patch.dict(os.environ,env,clear=True),patch.object(route,'receive') as receive,patch.object(route.consent,'persist') as persist:
            route.application(e,lambda s,h:statuses.append(s));receive.assert_not_called();persist.assert_not_called()
        self.assertEqual(statuses,['503 Service Unavailable'])
    def test_private_routes_are_not_exposed(self):
        statuses=[]
        with patch.dict(os.environ,{},clear=True):route.application({'PATH_INFO':'/operator/pilot/supervisor/start'},lambda s,h:statuses.append(s))
        self.assertEqual(statuses,['404 Not Found'])
if __name__=='__main__':unittest.main()

class RestrictedRuntime(unittest.TestCase):
    def test_explicit_profile_builds_only_pinned_runtime_dsn(self):
        from urllib.parse import urlsplit,unquote
        password='p'*40+'+/='
        e=route.runtime_environment({'NEXUS_FAMILY_CONSENT_PROFILE':'solo-current-v1','NEXUS_META_RUNTIME_PASSWORD':password,'NEXUS_META_POSTGRES_DSN':'postgresql://owner:fixture@foreign/production'})
        d=urlsplit(e['NEXUS_META_POSTGRES_DSN'])
        self.assertEqual(d.username,'nexus_pilot_runtime_v1');self.assertEqual(d.hostname,'dpg-dbqggalbedkc73dhkn30-a');self.assertEqual(unquote(d.password),password)
        self.assertNotIn('NEXUS_META_RUNTIME_PASSWORD',e)
    def test_missing_runtime_secret_never_falls_back_to_existing_dsn(self):
        with self.assertRaises(ValueError):route.runtime_environment({'NEXUS_FAMILY_CONSENT_PROFILE':'solo-current-v1','NEXUS_META_POSTGRES_DSN':'postgresql://owner:fixture@host/db'})
