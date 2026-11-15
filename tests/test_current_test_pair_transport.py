import json,sys,unittest
from datetime import datetime,timezone,timedelta
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import current_test_pair_refresh as pair


class Transport(unittest.TestCase):
    def old(self,scopes):return dict(access_token='A'*40,refresh_token='R'*40,granted_scopes=sorted(scopes),expires_at='2026-01-01T00:00:00+00:00')
    def fake(self,*,status=200,raw=b'{"access_token":"fixture"}'):
        calls=[]
        class Connection:
            def __init__(self,host,**kwargs):calls.append(('connect',host,kwargs['timeout']))
            def set_debuglevel(self,value):calls.append(('debug',value))
            def request(self,method,path,body,headers):calls.append(('request',method,path,parse_qs(body.decode()),headers))
            def getresponse(self):return self
            def read(self,size):calls.append(('read',size));return raw
            def close(self):calls.append(('close',))
        Connection.status=status
        return calls,Connection
    def test_fixed_origin_one_attempt_and_exact_lane_scopes(self):
        for scopes in (pair.READ_SCOPES,pair.WRITE_SCOPES):
            calls,connection=self.fake()
            with patch.object(pair.http.client,'HTTPSConnection',connection):pair.refresh_once(self.old(scopes),'fixture-secret')
            request=[c for c in calls if c[0]=='request'];self.assertEqual(len(request),1)
            self.assertEqual(request[0][1:3],('POST','/token'))
            self.assertEqual(set(request[0][3]['scope'][0].split()),scopes)
            self.assertEqual(calls[0],('connect','oauth2.googleapis.com',10));self.assertEqual(calls[-1],('close',))
    def test_redirect_and_oversize_never_retry(self):
        for kwargs in ({'status':302},{'raw':b'x'*65537},{'raw':b'{"a":1,"a":2}'}):
            calls,connection=self.fake(**kwargs)
            with patch.object(pair.http.client,'HTTPSConnection',connection),self.assertRaises((PermissionError,ValueError)):pair.refresh_once(self.old(pair.READ_SCOPES),'fixture')
            self.assertEqual(len([c for c in calls if c[0]=='request']),1)
    def test_unapproved_scopes_refused_before_connection(self):
        for scopes in ({'https://www.googleapis.com/auth/drive'},pair.READ_SCOPES|pair.WRITE_SCOPES):
            with patch.object(pair.http.client,'HTTPSConnection') as connect,self.assertRaises(PermissionError):pair.refresh_once(self.old(scopes),'fixture')
            connect.assert_not_called()
    def test_expiry_uses_request_time_and_scope_cannot_expand(self):
        old=self.old(pair.READ_SCOPES);sent=datetime(2026,1,1,tzinfo=timezone.utc)
        response=dict(access_token='N'*40,refresh_token='Q'*40,token_type='Bearer',expires_in=3600,scope=' '.join(old['granted_scopes']))
        result=pair.updated_credential(old,response,sent)
        self.assertEqual(datetime.fromisoformat(result['expires_at']),sent+timedelta(hours=1))
        self.assertEqual(result['granted_scopes'],old['granted_scopes'])
        with self.assertRaises(PermissionError):pair.updated_credential(old,response|{'scope':' '.join(pair.WRITE_SCOPES)},sent)


if __name__=='__main__':unittest.main()
