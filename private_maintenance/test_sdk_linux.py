"""Run in parent's official google-auth environment; no skip or network."""
import json,unittest
from types import SimpleNamespace
from unittest.mock import Mock,patch
import read_adapter as r
from read_decoder import READ

class Tests(unittest.TestCase):
    def setUp(self):
        self.env={'NEXUS_GOOGLE_CLIENT_ID':'fixture','NEXUS_GOOGLE_CLIENT_SECRET':'fixture'}
        self.old={'refresh_token':'r'*40,'granted_scopes':[READ,'openid']}
    def transport(self,data):
        return Mock(return_value=SimpleNamespace(status=200,data=json.dumps(data).encode(),headers={}))
    def response(self):return dict(access_token='a'*40,expires_in=3600,token_type='Bearer',scope=READ+' openid')
    def test_official_sdk_rotation_and_omission_exactly_once(self):
        for rotation in (None,'z'*40):
            data=self.response()
            if rotation:data['refresh_token']=rotation
            transport=self.transport(data)
            with patch('socket.socket',side_effect=AssertionError('network forbidden')):
                result=r.exchange(self.old,self.env,transport)
            self.assertEqual(result['refresh_token'],rotation or 'r'*40);self.assertEqual(transport.call_count,1)
    def test_explicit_null_or_broader_scope_rejected(self):
        for change in ({'scope':None},{'scope':'broad'},{'refresh_token':None},{'expires_in':True}):
            transport=self.transport(dict(self.response(),**change))
            with patch('socket.socket',side_effect=AssertionError('network forbidden')):
                with self.assertRaises(Exception):r.exchange(self.old,self.env,transport)
            self.assertEqual(transport.call_count,1)

if __name__=='__main__':unittest.main()
