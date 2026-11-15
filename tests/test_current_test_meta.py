import io,json,sys,unittest,urllib.error
from pathlib import Path
from types import SimpleNamespace
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import inspect_current_test_meta as meta


class MetaRead(unittest.TestCase):
    def setUp(self):
        self.env=dict(RENDER_SERVICE_ID=meta.SERVICE,NEXUS_CURRENT_TEST_SUPERVISOR_ENABLED='0',
            NEXUS_META_TEST_PHONE_NUMBER_ID=meta.PHONE,NEXUS_META_ACCESS_TOKEN='fixture-token-'+'s'*40,NEXUS_META_GRAPH_VERSION='v23.0')
    def opener(self,body=None,error=None):
        self.requests=[]
        class Response:
            status=200
            def __enter__(inner):return inner
            def __exit__(inner,*args):pass
            def read(inner,limit):return body
        def open_request(request,timeout):
            self.requests.append((request,timeout))
            if error:raise error
            return Response()
        return SimpleNamespace(open=open_request)
    def test_fixed_get_no_token_in_url_and_no_message(self):
        result=meta.inspect(self.env,opener=self.opener(json.dumps({'id':meta.PHONE}).encode()))
        self.assertEqual(result,'EXISTING_TEST_META_PHONE_VERIFIED')
        request,timeout=self.requests[0]
        self.assertEqual(request.full_url,'https://graph.facebook.com/v23.0/'+meta.PHONE+'?fields=id')
        self.assertEqual(request.method,'GET');self.assertIsNone(request.data);self.assertEqual(timeout,10)
        self.assertNotIn(self.env['NEXUS_META_ACCESS_TOKEN'],request.full_url)
    def test_exact_service_phone_and_gate_required_before_network(self):
        for change in ({'RENDER_SERVICE_ID':'other'},{'NEXUS_CURRENT_TEST_SUPERVISOR_ENABLED':'1'},
            {'NEXUS_META_TEST_PHONE_NUMBER_ID':'other'},{'NEXUS_META_ACCESS_TOKEN':'short'},
            {'NEXUS_META_GRAPH_VERSION':'v23.0/anything'}):
            opener=self.opener()
            with self.assertRaises((PermissionError,ValueError)):meta.inspect(self.env|change,opener=opener)
            self.assertEqual(self.requests,[])
    def test_expired_and_invalid_errors_are_redacted(self):
        for subcode,expected in ((463,'EXISTING_META_TOKEN_EXPIRED'),(467,'EXISTING_META_TOKEN_INVALID')):
            error=urllib.error.HTTPError('https://graph.facebook.com',400,'Bad Request',{},io.BytesIO(json.dumps({'error':{'code':190,'error_subcode':subcode,'message':self.env['NEXUS_META_ACCESS_TOKEN']}}).encode()))
            self.assertEqual(meta.inspect(self.env,opener=self.opener(error=error)),expected)
            self.assertEqual(len(self.requests),1)
    def test_wrong_id_malformed_and_oversize_are_unconfirmed(self):
        for body in (b'{"id":"other"}',b'broken',b'x'*4097):
            self.assertEqual(meta.inspect(self.env,opener=self.opener(body)),'UNCONFIRMED')
    def test_unknown_http_and_network_errors_never_retry(self):
        for error in (urllib.error.HTTPError('https://graph.facebook.com',403,'Forbidden',{},io.BytesIO(b'{}')),OSError('fixture')):
            self.assertIn(meta.inspect(self.env,opener=self.opener(error=error)),('META_READ_REFUSED','UNCONFIRMED'))
            self.assertEqual(len(self.requests),1)
    def test_redirects_never_followed(self):
        self.assertIsNone(meta.NoRedirect().redirect_request(None,None,302,'Moved',{},'https://other.example'))


if __name__=='__main__':unittest.main()
