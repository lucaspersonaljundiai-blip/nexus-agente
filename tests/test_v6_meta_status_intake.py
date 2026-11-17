import copy
import base64
import hashlib
import hmac
import io
import json
import unittest
from scripts.v6_meta_ingress_host_wsgi import V6MetaWebhookApplication, HOST, SERVICE, PATH
from scripts.v6_meta_status_intake import WABA, audit_records


class StatusTests(unittest.TestCase):
    def setUp(self):
        self.calls=[]
        self.env={'NEXUS_V6_META_INGRESS_ENABLED':'YES','RENDER_SERVICE_ID':SERVICE,
            'NEXUS_V6_META_CLICKS_ENABLED':'YES','NEXUS_V6_META_APP_SECRET':'s'*32,
            'NEXUS_V6_INGRESS_BINDING_JSON':json.dumps({'phone_id':'1368227223044885','sender':'5511999999999'})}
        self.payload={'object':'whatsapp_business_account','entry':[{'id':WABA,'changes':[
            {'field':'messages','value':{'messaging_product':'whatsapp','metadata':{'phone_number_id':'1368227223044885'},
                'statuses':[{'id':'wamid.test','recipient_id':'5511999999999','status':'delivered','timestamp':'1794880000'}]}}]}]}
        def factory(env):self.calls.append(1);raise RuntimeError('no DB status')
        self.app=V6MetaWebhookApplication(self.env,ingress_factory=factory)
    def request(self,payload=None,signature=None):
        raw=json.dumps(payload or self.payload).encode()
        e={'PATH_INFO':PATH,'REQUEST_METHOD':'POST','HTTP_HOST':HOST,'wsgi.url_scheme':'https',
           'QUERY_STRING':'','CONTENT_LENGTH':str(len(raw)),'CONTENT_TYPE':'application/json','wsgi.input':io.BytesIO(raw),
           'HTTP_X_HUB_SIGNATURE_256':signature or 'sha256='+hmac.new(b's'*32,raw,hashlib.sha256).hexdigest()}
        statuses=[]
        body=b''.join(self.app(e,lambda s,h:statuses.append(s)))
        return statuses[0],body
    def test_status_and_replay_ack_without_db_or_booking(self):
        for state in ('sent','delivered','read','failed'):
            self.payload['entry'][0]['changes'][0]['value']['statuses'][0]['status']=state
            for _ in range(2):
                self.assertEqual(self.request(),('200 OK',b'STATUS_IGNORED_NO_OPERATION'))
        self.assertEqual(self.calls,[])
    def test_mixed_click_status_batch_never_reaches_persistence(self):
        self.payload['entry'][0]['changes'].append({'field':'messages','value':{'messages':[{'type':'interactive'}]}})
        self.assertEqual(self.request()[0],'403 Forbidden')
        self.assertEqual(self.calls,[])
    def test_foreign_phone_sender_waba_unknown_status_rejected(self):
        for field in ('phone','sender','waba','status'):
            p=copy.deepcopy(self.payload);v=p['entry'][0]['changes'][0]['value']
            if field=='phone':v['metadata']['phone_number_id']='99999999'
            if field=='sender':v['statuses'][0]['recipient_id']='5511888888888'
            if field=='waba':p['entry'][0]['id']='other'
            if field=='status':v['statuses'][0]['status']='confirmed'
            self.assertEqual(self.request(p)[0],'403 Forbidden')
        self.assertEqual(self.calls,[])
    def test_invalid_signature_cannot_get_status_ack(self):
        self.assertEqual(self.request(signature='sha256='+'0'*64)[0],'403 Forbidden')
        self.assertEqual(self.calls,[])
    def test_plain_click_still_requires_durable_factory(self):
        p=copy.deepcopy(self.payload);v=p['entry'][0]['changes'][0]['value']
        del v['statuses'];v['messages']=[{'type':'interactive'}]
        self.assertEqual(self.request(p),('503 Service Unavailable',b'NOT_COMMITTED'))
        self.assertEqual(self.calls,[1])

    def enable_audit(self):
        self.env['NEXUS_V6_META_STATUS_AUDIT_ENABLED']='YES'
        self.env['NEXUS_V6_INGRESS_DIGEST_KEY_B64']=base64.b64encode(b'k'*32).decode()

    def test_delivery_observation_matches_outbox_digest_without_sensitive_logs(self):
        self.enable_audit()
        digest=hmac.new(b'k'*32,b'v6-meta-receipt\0wamid.test',hashlib.sha256).hexdigest()
        with self.assertLogs('scripts.v6_meta_ingress_host_wsgi',level='WARNING') as logs:
            self.assertEqual(self.request(),('200 OK',b'STATUS_IGNORED_NO_OPERATION'))
        self.assertEqual(logs.output,['WARNING:scripts.v6_meta_ingress_host_wsgi:V6_META_STATUS_DELIVERED RECEIPT='+digest+' CODES=NONE'])
        self.assertEqual(self.calls,[])

    def test_failure_code_only_never_provider_error_text(self):
        self.enable_audit()
        status=self.payload['entry'][0]['changes'][0]['value']['statuses'][0]
        status.update(status='failed',errors=[{'code':131047,'message':'PRIVATE_TOKEN_PHONE_ERROR'},
            {'code':'SECRET_STRING'}, {'code':True}, {'code':-1}, {'code':10000000},
            {'code':131047}])
        with self.assertLogs('scripts.v6_meta_ingress_host_wsgi',level='WARNING') as logs:
            self.assertEqual(self.request()[0],'200 OK')
        self.assertIn('V6_META_STATUS_FAILED',logs.output[0])
        self.assertTrue(logs.output[0].endswith('CODES=131047'))
        for private in ('PRIVATE','SECRET','wamid.test','5511999999999','1794880000'):
            self.assertNotIn(private,' '.join(logs.output))

    def test_bad_signature_foreign_binding_and_disabled_audit_never_log(self):
        with self.assertNoLogs('scripts.v6_meta_ingress_host_wsgi'):
            self.assertEqual(self.request()[0],'200 OK')
        self.enable_audit()
        with self.assertNoLogs('scripts.v6_meta_ingress_host_wsgi'):
            self.assertEqual(self.request(signature='sha256='+'0'*64)[0],'403 Forbidden')
            self.payload['entry'][0]['changes'][0]['value']['statuses'][0]['recipient_id']='5511888888888'
            self.assertEqual(self.request()[0],'403 Forbidden')

    def test_replay_and_out_of_order_are_only_observations(self):
        self.enable_audit()
        with self.assertLogs('scripts.v6_meta_ingress_host_wsgi',level='WARNING') as logs:
            for state in ('read','delivered','delivered','sent'):
                self.payload['entry'][0]['changes'][0]['value']['statuses'][0]['status']=state
                self.assertEqual(self.request()[0],'200 OK')
        self.assertEqual(len(logs.output),4)
        self.assertEqual(self.calls,[])

    def test_invalid_key_retains_ack_without_raw_data_or_operation(self):
        self.enable_audit();self.env['NEXUS_V6_INGRESS_DIGEST_KEY_B64']='!'
        with self.assertLogs('scripts.v6_meta_ingress_host_wsgi',level='WARNING') as logs:
            self.assertEqual(self.request()[0],'200 OK')
        self.assertEqual(logs.output,['WARNING:scripts.v6_meta_ingress_host_wsgi:V6_META_STATUS_AUDIT_UNAVAILABLE'])
        self.assertEqual(audit_records(json.dumps(self.payload).encode(),
            binding_json=self.env['NEXUS_V6_INGRESS_BINDING_JSON'],digest_key=b'short'),())
        self.assertEqual(self.calls,[])


if __name__=='__main__':unittest.main()
