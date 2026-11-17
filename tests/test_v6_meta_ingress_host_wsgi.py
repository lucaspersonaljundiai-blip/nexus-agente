import hashlib
import hmac
import io
import unittest
from scripts.v6_meta_ingress_host_wsgi import V6MetaWebhookApplication, HOST, SERVICE, PATH, ACK


class WebhookTests(unittest.TestCase):
    def setUp(self):
        self.calls=[]
        self.result='SELECTED'
        self.env={'NEXUS_V6_META_INGRESS_ENABLED':'YES','RENDER_SERVICE_ID':SERVICE,
                  'NEXUS_V6_META_VERIFY_TOKEN':'v'*48,'NEXUS_V6_META_CLICKS_ENABLED':'YES',
                  'NEXUS_V6_META_APP_SECRET':'s'*32}
        outer=self
        class Ingress:
            def receive(self,raw,signature,**kw):
                outer.calls.append((raw,kw['offer_ref']));return outer.result
        self.app=V6MetaWebhookApplication(self.env,ingress_factory=lambda env:(Ingress(),'offer'))
    def request(self,method='GET',raw=b'{}',**extra):
        e={'PATH_INFO':PATH,'REQUEST_METHOD':method,'HTTP_HOST':HOST,'wsgi.url_scheme':'https',
           'QUERY_STRING':'','CONTENT_LENGTH':str(len(raw)) if method=='POST' else '0',
           'CONTENT_TYPE':'application/json','wsgi.input':io.BytesIO(raw),
           'HTTP_X_HUB_SIGNATURE_256':'sha256='+hmac.new(b's'*32,raw,hashlib.sha256).hexdigest()}
        e.update(extra);statuses=[]
        body=b''.join(self.app(e,lambda s,h:statuses.append(s)))
        return statuses[0],body
    def test_challenge_exact_token_no_db_or_booking(self):
        q='hub.mode=subscribe&hub.verify_token='+'v'*48+'&hub.challenge=123'
        self.assertEqual(self.request(QUERY_STRING=q),('200 OK',b'123'))
        self.assertEqual(self.calls,[])
        self.assertEqual(self.request(QUERY_STRING=q+'&extra=1'),('200 OK',b'123'))
        for bad in (q+'&hub.challenge=456',q.replace('v'*48,'wrong'),q.replace('hub.mode=subscribe&',''),q+'&extra=1&extra=2'):
            self.assertEqual(self.request(QUERY_STRING=bad)[0],'403 Forbidden')
    def test_every_known_commit_or_replay_acknowledged(self):
        for r in ACK:
            self.result=r
            self.assertEqual(self.request('POST')[0],'200 OK')
        self.assertEqual(len(self.calls),4)
    def test_verification_diagnostics_never_log_request_secrets(self):
        secret='private-verification-material'
        q='hub.mode=subscribe&hub.verify_token='+secret+'&hub.challenge=123'
        with self.assertLogs('scripts.v6_meta_ingress_host_wsgi',level='WARNING') as logs:
            self.assertEqual(self.request(QUERY_STRING=q)[0],'403 Forbidden')
        self.assertEqual(logs.output,['WARNING:scripts.v6_meta_ingress_host_wsgi:V6_META_VERIFY_DENIED_TOKEN'])
        self.assertNotIn(secret,''.join(logs.output))
    def test_random_challenge_string_and_control_character_rejection(self):
        q='hub.mode=subscribe&hub.verify_token='+'v'*48+'&hub.challenge='
        self.assertEqual(self.request(QUERY_STRING=q+'abc-Z_123'),('200 OK',b'abc-Z_123'))
        for bad in ('','x'*257,'abc%0Adef','%C3%A1'):
            self.assertEqual(self.request(QUERY_STRING=q+bad)[0],'403 Forbidden')
    def test_no_ack_on_denial_or_unknown(self):
        for r in ('DENIED','UNKNOWN',None):
            self.result=r
            self.assertEqual(self.request('POST')[0],'503 Service Unavailable')
    def test_bad_signature_rejected_before_factory(self):
        self.assertEqual(self.request('POST',HTTP_X_HUB_SIGNATURE_256='sha256='+'0'*64)[0],'403 Forbidden')
        self.assertEqual(self.calls,[])
    def test_disabled_and_wrong_host_never_receive(self):
        self.assertEqual(self.request('POST',HTTP_HOST='example.invalid')[0],'503 Service Unavailable')
        self.env['NEXUS_V6_META_CLICKS_ENABLED']='NO'
        self.assertEqual(self.request('POST')[0],'503 Service Unavailable')
        self.assertEqual(self.calls,[])
    def test_frame_size_query_and_other_routes_denied(self):
        for extra in ({'CONTENT_LENGTH':'32769'},{'CONTENT_LENGTH':'2','wsgi.input':io.BytesIO(b'')},
                      {'HTTP_TRANSFER_ENCODING':'chunked'},{'QUERY_STRING':'run=foreign'}):
            self.assertEqual(self.request('POST',**extra)[0],'403 Forbidden')
        self.assertEqual(self.request('POST',PATH_INFO='/operator/start')[0],'404 Not Found')
        self.assertEqual(self.calls,[])
    def test_uncertain_receive_is_not_replayed(self):
        calls=[]
        def factory(env):
            calls.append(1);raise RuntimeError('uncertain')
        self.app=V6MetaWebhookApplication(self.env,ingress_factory=factory)
        self.assertEqual(self.request('POST')[0],'503 Service Unavailable')
        self.assertEqual(calls,[1])


if __name__=='__main__':unittest.main()
