"""Actual signed ingress/AES core behind WSGI, scripted DBAPI only; no Meta/PG."""
import io
import unittest
from unittest.mock import Mock,patch
import test_meta_authenticated_ingress_pg as fixture
from nexus_adaptacao.meta_authenticated_ingress_http import AuthenticatedMetaIngressHTTP,MAX_BODY


class HTTPTests(unittest.TestCase):
    def setUp(self):
        self.f=fixture.IngressTests();self.f.setUp()
        self.core=self.f.service();self.app=AuthenticatedMetaIngressHTTP(ingress=self.core,enabled=True)
        self.raw,self.signature=self.f.signed(self.f.payload())
        self.addCleanup(patch.stopall)
        patch('socket.socket',side_effect=AssertionError('No network')).start()
    def call(self,raw=None,signature=None,app=None,**changes):
        raw=self.raw if raw is None else raw
        env={'REQUEST_METHOD':'POST','CONTENT_TYPE':'application/json','CONTENT_LENGTH':str(len(raw)),
            'wsgi.input':io.BytesIO(raw),'HTTP_X_HUB_SIGNATURE_256':self.signature if signature is None else signature}
        out={}
        body=b''.join((self.app if app is None else app)(env|changes,
            lambda status,headers:out.update(status=int(status[:3]),headers=dict(headers))))
        out['body']=body
        self.assertEqual('no-store',out['headers']['Cache-Control'])
        self.assertEqual(str(len(body)),out['headers']['Content-Length'])
        for secret in (b'synthetic action',b'5511999990000',b'wamid.synthetic-1',fixture.SECRET):self.assertNotIn(secret,body)
        return out
    def test_signed_capture_ack_only_after_committed_readback_and_replay(self):
        result=self.call();self.assertEqual((200,b'received'),(result['status'],result['body']))
        self.assertEqual(2,self.f.db.commits);self.assertEqual(1,len(self.f.db.rows))
        self.assertEqual(200,self.call()['status']);self.assertEqual(1,len(self.f.db.rows))
        payload=self.f.payload();payload['entry'][0]['id']='new-wrapper'
        raw,sig=self.f.signed(payload)
        self.assertEqual(200,self.call(raw,sig)['status']);self.assertEqual(1,len(self.f.db.rows))
    def test_same_message_id_different_signed_body_unavailable(self):
        self.call();payload=self.f.payload();self.f.message(payload)['text']['body']='different text'
        raw,sig=self.f.signed(payload)
        result=self.call(raw,sig)
        self.assertEqual((503,b'unavailable'),(result['status'],result['body']))
        self.assertEqual(1,len(self.f.db.rows))
    def test_disabled_before_input_and_db_and_exact_core_dependency(self):
        disabled=AuthenticatedMetaIngressHTTP(ingress=self.core)
        stream=Mock();stream.read.side_effect=AssertionError('No read')
        self.assertEqual(503,self.call(app=disabled,**{'wsgi.input':stream})['status'])
        stream.read.assert_not_called();self.assertEqual(0,self.f.db.connections)
        with self.assertRaises(ValueError):AuthenticatedMetaIngressHTTP(ingress=lambda *_:True,enabled=True)
        with self.assertRaises(ValueError):AuthenticatedMetaIngressHTTP(ingress=self.core,enabled=1)
    def test_methods_size_contenttype_and_framing_do_not_reach_db(self):
        for changes,status in (({'REQUEST_METHOD':'GET'},405),({'REQUEST_METHOD':'PUT'},405),
                ({'CONTENT_LENGTH':str(MAX_BODY+1)},413),({'CONTENT_LENGTH':'9'*9000},413),
                ({'CONTENT_LENGTH':'-1'},411),({'CONTENT_LENGTH':None},411),({'CONTENT_LENGTH':'0'},400),
                ({'CONTENT_TYPE':'text/plain'},415),({'HTTP_TRANSFER_ENCODING':'chunked'},400),
                ({'HTTP_CONTENT_ENCODING':'gzip'},400),({'QUERY_STRING':'verified=true'},400)):
            with self.subTest(changes=changes):self.assertEqual(status,self.call(**changes)['status'])
        self.assertEqual(0,self.f.db.connections)
    def test_short_nonbyte_and_raising_stream_fail_without_db(self):
        for read,status in ((lambda n:b'',400),(lambda n:'text',400)):
            stream=Mock();stream.read.side_effect=read
            self.assertEqual(status,self.call(**{'wsgi.input':stream})['status'])
            stream.read.assert_called_once_with(len(self.raw))
        stream=Mock();stream.read.side_effect=OSError('synthetic-secret')
        self.assertEqual(503,self.call(**{'wsgi.input':stream})['status']);self.assertEqual(0,self.f.db.connections)
    def test_hmac_precedes_parse_no_caller_verified_flag_and_raw_signature_unchanged(self):
        # Invalid JSON with wrong signature must stop at HMAC, not JSON parsing.
        with patch('nexus_adaptacao.integration_envelope.json.loads',side_effect=AssertionError('No parse')) as parse:
            self.assertEqual(503,self.call(b'not-json','sha256='+'0'*64,verified=True)['status'])
            parse.assert_not_called()
        self.assertEqual(0,self.f.db.connections)
        self.assertEqual(503,self.call(signature=' '+self.signature,verified=True)['status'])
        self.assertEqual(0,self.f.db.connections)
        # Core accepts its documented case-insensitive digest; adapter doesn't normalize.
        self.assertEqual(200,self.call(signature=self.signature[:7]+self.signature[7:].upper())['status'])
    def test_uncertain_commit_never_ack(self):
        self.f.db.lose_ack=True
        result=self.call();self.assertEqual((503,b'unavailable'),(result['status'],result['body']))
        self.assertEqual(1,self.f.db.connections);self.assertEqual(1,self.f.db.commits)
        self.assertEqual(1,len(self.f.db.rows))
    def test_start_response_failure_does_not_retry_capture(self):
        env={'REQUEST_METHOD':'POST','CONTENT_TYPE':'application/json','CONTENT_LENGTH':str(len(self.raw)),
            'wsgi.input':io.BytesIO(self.raw),'HTTP_X_HUB_SIGNATURE_256':self.signature}
        response=Mock(side_effect=RuntimeError('client disconnected'))
        with self.assertRaises(RuntimeError):self.app(env,response)
        response.assert_called_once();self.assertEqual(2,self.f.db.connections);self.assertEqual(2,self.f.db.commits)

    def test_corrupt_readback_after_commit_never_ack_or_retry(self):
        self.f.db.corrupt_readback=True
        result=self.call()
        self.assertEqual((503,b'unavailable'),(result['status'],result['body']))
        self.assertEqual(2,self.f.db.connections);self.assertEqual(1,len(self.f.db.rows))
