"""Synthetic signed bytes and fake HTTPS only; no service, provider or secrets."""
import hashlib,hmac,io,json,unittest
from unittest.mock import patch
from nexus_adaptacao import test_signed_webhook_relay as relay
from nexus_adaptacao import test_inbound_public_wsgi as inbox


class SignedRelay(unittest.TestCase):
    def setUp(self):
        self.env={relay.ENABLE:'1','RENDER_SERVICE_ID':relay.SERVICE,
            'NEXUS_META_PROBE_ENABLED':'1','NEXUS_META_APP_SECRET':'s'*32,
            'NEXUS_META_ALLOWED_TEST_SENDER':'5511999999999',
            'NEXUS_SOLO_TEST_RECIPIENT':'5511999999999',
            'NEXUS_META_TEST_PHONE_NUMBER_ID':'123456789',
            'NEXUS_META_CLINIC_PHONE_IDS_JSON':'{"nexus-piloto":"123456789"}'}
        self.value={'messaging_product':'whatsapp','metadata':{'phone_number_id':'123456789'},
            'messages':[{'from':'5511999999999','id':'fixture-message','type':'text','text':{'body':'teste'}}]}
    def request(self,raw=None,**changes):
        if raw is None:raw=json.dumps({'object':'whatsapp_business_account','entry':[{'changes':[{'field':'messages','value':self.value}]}]}).encode()
        signature='sha256='+hmac.new(b's'*32,raw,hashlib.sha256).hexdigest()
        return dict(PATH_INFO=relay.PATH,REQUEST_METHOD='POST',QUERY_STRING='',CONTENT_TYPE='application/json',CONTENT_LENGTH=str(len(raw)),HTTP_X_HUB_SIGNATURE_256=signature,**{'wsgi.input':io.BytesIO(raw)})|changes
    def run_request(self,request=None,env=None,forward=True):
        response=[]
        with patch.object(relay,'_forward',return_value=forward) as send:
            body=b''.join(relay.application(request or self.request(),lambda status,headers:response.append((status,headers)),env or self.env))
        self.assertEqual(len(response),1)
        return response[0][0],body,send
    def test_signed_single_test_sender_forwards_identical_bytes_only(self):
        request=self.request(HTTP_COOKIE='never-forward',HTTP_AUTHORIZATION='never-forward')
        raw=request['wsgi.input'].getvalue();status,body,send=self.run_request(request)
        self.assertEqual((status,body),('200 OK',b'ok'))
        send.assert_called_once_with(raw,request['HTTP_X_HUB_SIGNATURE_256'])
    def test_signature_failure_never_forwards(self):
        status,_,send=self.run_request(self.request(HTTP_X_HUB_SIGNATURE_256='sha256='+'0'*64))
        self.assertEqual(status,'403 Forbidden');send.assert_not_called()
    def test_foreign_sender_or_status_recipient_never_forwards(self):
        for value in [dict(self.value,messages=[{'from':'5511888888888'}]),dict(self.value,messages=[],statuses=[{'recipient_id':'5511888888888'}])]:
            self.value=value;status,_,send=self.run_request()
            self.assertEqual(status,'403 Forbidden');send.assert_not_called()
    def test_own_status_supported(self):
        self.value=dict(self.value,messages=[],statuses=[{'recipient_id':'5511999999999','status':'sent'}])
        self.assertEqual(self.run_request()[0],'200 OK')
    def test_other_phone_and_clinic_refused(self):
        self.value['metadata']['phone_number_id']='987654321'
        self.assertEqual(self.run_request()[0],'403 Forbidden')
        self.assertEqual(self.run_request(env=self.env|{'NEXUS_META_CLINIC_PHONE_IDS_JSON':'{"other-clinic":"123456789"}'})[0],'503 Service Unavailable')
    def test_explicit_mode_service_and_consent_exclusion_required(self):
        for changes in [{relay.ENABLE:'0'},{'RENDER_SERVICE_ID':'other'},{'NEXUS_FAMILY_CONSENT_ONLY_ENABLED':'1'},{'NEXUS_META_PROBE_ENABLED':'0'}]:
            with self.subTest(changes=changes):
                status,_,send=self.run_request(env=self.env|changes)
                self.assertEqual(status,'503 Service Unavailable');send.assert_not_called()
    def test_request_boundary_rejected_before_network(self):
        for changes,status in [({'QUERY_STRING':'target=other'},'400 Bad Request'),({'HTTP_TRANSFER_ENCODING':'chunked'},'400 Bad Request'),({'REQUEST_METHOD':'GET'},'400 Bad Request'),({'CONTENT_TYPE':'text/plain'},'415 Unsupported Media Type'),({'CONTENT_LENGTH':'9'*200},'411 Length Required'),({'CONTENT_LENGTH':'256001'},'413 Content Too Large')]:
            with self.subTest(changes=changes):
                result,_,send=self.run_request(self.request(**changes))
                self.assertEqual(result,status);send.assert_not_called()
    def test_truncated_input_and_duplicate_keys_refused(self):
        status,_,send=self.run_request(self.request(**{'wsgi.input':io.BytesIO(b'{}')}))
        self.assertEqual(status,'503 Service Unavailable');send.assert_not_called()
        raw=b'{"object":"whatsapp_business_account","object":"other","entry":[]}'
        status,_,send=self.run_request(self.request(raw=raw))
        self.assertEqual(status,'503 Service Unavailable');send.assert_not_called()
    def test_upstream_unknown_not_success_and_no_retry(self):
        self.assertEqual(self.run_request(forward=False)[0],'503 Service Unavailable')
        with patch.object(relay,'_forward',side_effect=TimeoutError()) as send:
            response=[];relay.application(self.request(),lambda s,h:response.append(s),self.env)
        self.assertEqual(response,['503 Service Unavailable']);self.assertEqual(send.call_count,1)
    def test_https_origin_path_headers_fixed_and_redirect_not_followed(self):
        for code,body,expected in [(200,b'ok',True),(302,b'ok',False),(200,b'<html>',False)]:
            with self.subTest(code=code,body=body),patch.object(relay.http.client,'HTTPSConnection') as connection:
                connection.return_value.getresponse.return_value.status=code
                connection.return_value.getresponse.return_value.read.return_value=body
                self.assertIs(relay._forward(b'fixture','signature'),expected)
                self.assertEqual(connection.call_args.args,(relay.HOST,))
                connection.return_value.request.assert_called_once_with('POST',relay.PATH,body=b'fixture',headers={'Content-Type':'application/json','X-Hub-Signature-256':'signature','Content-Length':'7'})
                connection.return_value.close.assert_called_once()
    def test_inbox_default_off_and_mutually_exclusive_modes(self):
        with patch.dict(inbox.os.environ,self.env|{'NEXUS_FAMILY_CONSENT_ONLY_ENABLED':'1'},clear=True),patch.object(relay,'application') as target:
            response=[];inbox.application(self.request(),lambda s,h:response.append(s))
            self.assertEqual(response,['503 Service Unavailable']);target.assert_not_called()


if __name__=='__main__':unittest.main()
