"""End-to-end offline WhatsApp webhook: signed -> encrypted, never Meta ACK.

Only fictional test payloads; no public HTTP server and no WhatsApp sends.
"""
from datetime import datetime,timezone
import sqlite3
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from nexus_adaptacao.meta_preproduction_ingress_contract import (
    MetaPreproductionIngressContract,
)
from nexus_adaptacao.meta_encrypted_preproduction_inbox import WhatsAppEncryptedIngress
from test_meta_encrypted_preproduction_inbox_20261021 import (
    SECRET,INDEX,KEYS,PHONES,NOW,batch,mock_message,mock_status,signed,
)

TOKEN='nexus-test-verify-token-secure-length-000000000'
PATH='/integrations/meta/webhook'


class PreproductionWebhookIngressContractTests(unittest.TestCase):
    def setUp(self):
        temp=TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.db=Path(temp.name)/'whatsapp.sqlite'
        self.inbox=WhatsAppEncryptedIngress(
            self.db,app_secret=SECRET,index_key=INDEX,
            data_keys=KEYS,clinic_phone_ids=PHONES)
        self.adapter=MetaPreproductionIngressContract(
            self.inbox,verify_token=TOKEN)

    def post(self,payload,**changes):
        raw,signature=signed(payload)
        args={
            'method':'POST','path':PATH,'https_attested':True,
            'body':raw,'signature':signature,'now':NOW,
        }
        return self.adapter.inspect(**{**args,**changes})

    def query(self,token=TOKEN,challenge='123456789'):
        return ('hub.mode=subscribe&hub.verify_token='+token+
                '&hub.challenge='+challenge)

    def test_01_get_proves_challenge_but_not_live_subscription(self):
        response=self.adapter.inspect(
            method='GET',path=PATH,https_attested=True,
            raw_query=self.query())
        self.assertEqual(response['http_status'],200)
        self.assertEqual(response['body'],'123456789')
        self.assertTrue(response['simulated_subscription_only'])
        self.assertFalse(response['provider_post_ack_authorized'])
        self.assertEqual(self.inbox.counts('clinic-a'),{})

    def test_02_wrong_get_token_rejected_without_body_leak(self):
        with self.assertRaises(PermissionError) as raised:
            self.adapter.inspect(
                method='GET',path=PATH,https_attested=True,
                raw_query=self.query('bad-secret'))
        self.assertNotIn('bad-secret',str(raised.exception))

    def test_03_message_signed_post_persisted_but_never_acked(self):
        result=self.post(batch(messages=[mock_message()]))
        self.assertEqual(result['http_status'],503)
        self.assertEqual(result['body'],'preproduction_ingress_only')
        self.assertTrue(result['signature_verified'])
        self.assertTrue(result['encrypted_durable_local'])
        self.assertEqual(result['encrypted_events_added'],1)
        self.assertEqual(result['appointments_created'],0)
        self.assertFalse(result['provider_post_ack_authorized'])
        self.assertFalse(result['live_whatsapp_connected'])
        self.assertEqual(self.inbox.counts('clinic-a'),{'message':1})

    def test_04_replayed_signed_post_still_does_not_ack(self):
        payload=batch(messages=[mock_message()])
        first=self.post(payload)
        again=self.post(payload)
        self.assertEqual((first['encrypted_events_added'],
                          again['encrypted_events_added']),(1,0))
        self.assertEqual(again['duplicate_events'],1)
        self.assertEqual(again['http_status'],503)
        self.assertFalse(again['provider_post_ack_authorized'])
        self.assertEqual(self.inbox.counts('clinic-a'),{'message':1})

    def test_05_delivered_status_is_kept_encrypted_without_booking(self):
        result=self.post(batch(statuses=[mock_status()]))
        self.assertEqual(result['encrypted_events_added'],1)
        self.assertEqual(result['appointments_created'],0)
        self.assertEqual(self.inbox.counts('clinic-a'),{'status':1})

    def test_06_invalid_signed_provider_event_does_not_ack_or_store(self):
        response=self.post(batch(messages=[mock_message()],
                                 statuses=[mock_status()]))
        self.assertEqual(response['http_status'],503)
        self.assertEqual(response['body'],'inbound_unavailable')
        self.assertFalse(response['provider_post_ack_authorized'])
        self.assertEqual(self.inbox.counts('clinic-a'),{})

    def test_07_cross_clinic_channel_denied(self):
        response=self.post(batch(
            phone='999999999999',messages=[mock_message()]))
        self.assertEqual(response['http_status'],403)
        self.assertEqual(self.inbox.counts('clinic-a'),{})
        self.assertEqual(self.inbox.counts('clinic-b'),{})

    def test_08_hmac_bad_signature_has_no_storage_effect(self):
        raw,sig=signed(batch(messages=[mock_message()]))
        result=self.adapter.inspect(
            method='POST',path=PATH,https_attested=True,
            body=raw+b' ',signature=sig,now=NOW)
        self.assertEqual(result['http_status'],403)
        self.assertEqual(result['body'],'unauthorized_webhook')
        self.assertEqual(self.inbox.counts('clinic-a'),{})

    def test_09_untrusted_https_indicator_never_accepted(self):
        for attested in (False,None,'true',1):
            with self.subTest(v=attested),self.assertRaises(PermissionError):
                self.post(batch(messages=[mock_message()]),
                          https_attested=attested)
        self.assertEqual(self.inbox.counts('clinic-a'),{})

    def test_10_route_mismatch_cannot_save_callbacks(self):
        for bad in ('/','//integrations/meta/webhook',
                    PATH+'/',PATH+'?token=x',
                    'https://evil.test'+PATH):
            with self.subTest(route=bad),self.assertRaises(PermissionError):
                self.post(batch(messages=[mock_message()]),path=bad)
        self.assertEqual(self.inbox.counts('clinic-a'),{})

    def test_11_payload_with_wrong_content_type_rejected(self):
        with self.assertRaises(ValueError):
            self.post(batch(messages=[mock_message()]),
                      content_type='text/plain')
        self.assertEqual(self.inbox.counts('clinic-a'),{})

    def test_12_query_string_on_post_rejected(self):
        with self.assertRaises(ValueError):
            self.post(batch(messages=[mock_message()]),raw_query='secret=x')
        self.assertEqual(self.inbox.counts('clinic-a'),{})

    def test_13_unsupported_http_methods_rejected(self):
        with self.assertRaises(ValueError):
            self.adapter.inspect(method='PUT',path=PATH,https_attested=True)
        with self.assertRaises(ValueError):
            self.adapter.inspect(method='PATCH',path=PATH,https_attested=True)

    def test_14_missing_signature_never_accepted(self):
        result=None
        with self.assertRaises(PermissionError):
            self.post(batch(messages=[mock_message()]),signature='')
        self.assertEqual(self.inbox.counts('clinic-a'),{})

    def test_15_storage_failure_cannot_turn_into_provider_ack(self):
        with patch.object(self.inbox,'persist_signed',
                          side_effect=sqlite3.OperationalError('disk full secret')):
            result=self.post(batch(messages=[mock_message()]))
        self.assertEqual(result['http_status'],503)
        self.assertEqual(result['body'],'inbound_unavailable')
        self.assertNotIn('secret',str(result))
        self.assertFalse(result['provider_post_ack_authorized'])

    def test_16_clock_without_timezone_rejected_before_storage(self):
        with self.assertRaises(ValueError):
            self.post(batch(messages=[mock_message()]),
                      now=datetime(2026,10,21,12))
        self.assertEqual(self.inbox.counts('clinic-a'),{})

    def test_17_provider_body_size_restrictions(self):
        raw=b'{' + b'x'*(64*1024)
        with self.assertRaises(ValueError):
            self.adapter.inspect(method='POST',path=PATH,
                https_attested=True,body=raw,signature='sha256='+'0'*64,
                now=NOW)
        self.assertEqual(self.inbox.counts('clinic-a'),{})

    def test_18_message_raw_text_does_not_appear_in_result_or_sqlite(self):
        result=self.post(batch(messages=[mock_message()]))
        raw_database=self.db.read_bytes()
        self.assertNotIn(b'FICTIONAL_SECRET_PATIENT_TEXT',raw_database)
        self.assertNotIn('FICTIONAL_SECRET_PATIENT_TEXT',str(result))

    def test_19_constructor_rejects_fake_inbox_or_short_verify_token(self):
        with self.assertRaises(TypeError):
            MetaPreproductionIngressContract(object(),verify_token=TOKEN)
        with self.assertRaises(ValueError):
            MetaPreproductionIngressContract(self.inbox,verify_token='abc')

    def test_20_missing_post_time_does_not_save(self):
        with self.assertRaises(ValueError):
            self.post(batch(messages=[mock_message()]),now=None)
        self.assertEqual(self.inbox.counts('clinic-a'),{})


if __name__=='__main__':
    unittest.main()
