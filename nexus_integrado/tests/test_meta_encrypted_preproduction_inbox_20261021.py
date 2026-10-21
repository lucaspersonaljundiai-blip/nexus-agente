"""Adversarial fictional WhatsApp signed webhook durable encryption tests.

Only fake identifiers. All network and real patients are explicitly absent.
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timedelta,timezone
import hashlib
import hmac
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

from nexus_adaptacao.meta_encrypted_preproduction_inbox import WhatsAppEncryptedIngress

NOW=datetime(2026,10,21,20,0,tzinfo=timezone.utc)
SECRET=b'nexus-synthetic-meta-secret-change-me!!'
INDEX=b'Q'*32
KEYS={'clinic-a':b'A'*32,'clinic-b':b'B'*32}
PHONES={'clinic-a':'12345678901','clinic-b':'12345678902'}
PII_MARKER='FICTIONAL_SECRET_PATIENT_TEXT_NEVER_STORE_PLAINTEXT'


def mock_message(event_id='wamid.test.message.0001', body=PII_MARKER):
    return {'id':event_id,'from':'5511999999999','timestamp':'1792590000',
            'type':'text','text':{'body':body}}


def mock_status(event_id='wamid.test.outbound.0001',state='delivered',
                stamp='1792590000'):
    return {'id':event_id,'status':state,'timestamp':stamp,
            'recipient_id':'5511999999999'}


def batch(*,phone=PHONES['clinic-a'],messages=None,statuses=None):
    value={'messaging_product':'whatsapp',
           'metadata':{'phone_number_id':phone,'display_phone_number':'5511998887777'}}
    if messages is not None: value['messages']=messages
    if statuses is not None: value['statuses']=statuses
    return {'object':'whatsapp_business_account','entry':[{'changes':[
        {'field':'messages','value':value}]}]}


def signed(payload):
    raw=json.dumps(payload,separators=(',',':'),ensure_ascii=False).encode()
    return raw,'sha256='+hmac.new(SECRET,raw,hashlib.sha256).hexdigest()


class MetaEncryptedPreproductionInboxTests(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)/'inbound.sqlite'
        self.inbox=self.reopen()

    def reopen(self):
        return WhatsAppEncryptedIngress(self.path,app_secret=SECRET,
                                        index_key=INDEX,data_keys=KEYS,
                                        clinic_phone_ids=PHONES)

    def store(self,payload,now=NOW):
        raw,signature=signed(payload)
        return self.inbox.persist_signed(raw,signature,now=now)

    def row(self,clinic='clinic-a'):
        with sqlite3.connect(self.path) as db:
            return db.execute('''SELECT event_ref,event_hash,kind,nonce,ciphertext,
                received_at,expires_at FROM meta_encrypted_ingress
                WHERE clinic_id=?''',(clinic,)).fetchall()

    def test_01_signed_message_is_durable_and_not_provider_ack(self):
        outcome=self.store(batch(messages=[mock_message()]))
        self.assertEqual(outcome['new_events'],1)
        self.assertEqual(outcome['duplicates'],0)
        self.assertFalse(outcome['provider_ack_allowed'])
        self.assertFalse(outcome['live_whatsapp_connected'])
        self.assertFalse(outcome['worker_processing_enabled'])
        self.assertEqual(outcome['messages_sent'],0)
        self.assertEqual(outcome['bookings_confirmed'],0)
        self.assertEqual(self.inbox.counts('clinic-a'),{'message':1})

    def test_02_no_patient_or_phone_in_sqlite_plaintext(self):
        self.store(batch(messages=[mock_message()]))
        raw=self.path.read_bytes()
        for secret in (PII_MARKER.encode(),b'5511999999999',b'wamid.test.message'):
            self.assertNotIn(secret,raw)
        record=self.row()[0]
        self.assertEqual(record[2],'message')
        self.assertEqual(len(record[3]),12)
        self.assertEqual(len(record[0]),64)
        self.assertEqual(len(record[1]),64)

    def test_03_identical_retry_is_idempotent(self):
        payload=batch(messages=[mock_message()])
        first=self.store(payload)
        second=self.store(payload)
        self.assertEqual((first['new_events'],second['new_events']),(1,0))
        self.assertEqual(second['duplicates'],1)
        self.assertEqual(len(self.row()),1)

    def test_04_changed_message_with_reused_provider_id_is_quarantined(self):
        self.store(batch(messages=[mock_message()]))
        with self.assertRaises(ValueError):
            self.store(batch(messages=[mock_message(body='DIFFERENT')]))
        self.assertEqual(len(self.row()),1)

    def test_05_storage_is_atomic_when_later_event_conflicts(self):
        self.store(batch(messages=[mock_message('wamid.test.existing')]))
        with self.assertRaises(ValueError):
            self.store(batch(messages=[
                mock_message('wamid.test.fresh'),
                mock_message('wamid.test.existing',body='changed')
            ]))
        self.assertEqual(len(self.row()),1)

    def test_06_status_event_is_supported_and_deduped(self):
        payload=batch(statuses=[mock_status()])
        self.assertEqual(self.store(payload)['new_events'],1)
        self.assertEqual(self.store(payload)['duplicates'],1)
        self.assertEqual(self.inbox.counts('clinic-a'),{'status':1})

    def test_07_different_delivery_states_do_not_collide(self):
        self.store(batch(statuses=[mock_status(state='sent')]))
        self.store(batch(statuses=[mock_status(state='delivered')]))
        self.store(batch(statuses=[mock_status(state='read')]))
        self.assertEqual(self.inbox.counts('clinic-a'),{'status':3})

    def test_08_batch_message_count_and_retry_survives_restart(self):
        payload=batch(messages=[
            mock_message('wamid.test.one'),
            mock_message('wamid.test.two'),
            mock_message('wamid.test.three')])
        self.assertEqual(self.store(payload)['new_events'],3)
        self.inbox=self.reopen()
        self.assertEqual(self.store(payload)['duplicates'],3)
        self.assertEqual(len(self.row()),3)

    def test_09_phone_routing_is_clinic_isolated(self):
        self.store(batch(messages=[mock_message()],phone=PHONES['clinic-a']))
        self.store(batch(messages=[mock_message()],phone=PHONES['clinic-b']))
        self.assertEqual(self.inbox.counts('clinic-a'),{'message':1})
        self.assertEqual(self.inbox.counts('clinic-b'),{'message':1})
        self.assertNotEqual(self.row('clinic-a')[0][0],self.row('clinic-b')[0][0])

    def test_10_unknown_phone_cannot_be_stored(self):
        with self.assertRaises(PermissionError):
            self.store(batch(phone='999999999999',messages=[mock_message()]))
        self.assertEqual(self.row(),[])

    def test_11_signature_mismatch_prevents_write(self):
        raw,sig=signed(batch(messages=[mock_message()]))
        with self.assertRaises(PermissionError):
            self.inbox.persist_signed(raw.replace(b'FICTIONAL',b'MODIFIED'),sig,now=NOW)
        self.assertEqual(self.row(),[])

    def test_12_signed_duplicate_json_keys_are_denied(self):
        raw=b'{"object":"whatsapp_business_account","object":"whatsapp_business_account","entry":[]}'
        sig='sha256='+hmac.new(SECRET,raw,hashlib.sha256).hexdigest()
        with self.assertRaises(ValueError):
            self.inbox.persist_signed(raw,sig,now=NOW)
        self.assertEqual(self.row(),[])

    def test_13_no_empty_or_mixed_event_is_accepted(self):
        cases=(batch(messages=[]),batch(statuses=[]),
               batch(messages=[mock_message()],statuses=[mock_status()]))
        for candidate in cases:
            with self.subTest(candidate=candidate),self.assertRaises(ValueError):
                self.store(candidate)
        self.assertEqual(len(self.row()),0)

    def test_14_invalid_status_and_timestamp_are_denied(self):
        for status,ts in (('unknown','1792590000'),('read','invalid')):
            with self.subTest(status=status,ts=ts),self.assertRaises(ValueError):
                self.store(batch(statuses=[mock_status(state=status,stamp=ts)]))
        self.assertEqual(self.row(),[])

    def test_15_invalid_credentials_and_ambiguous_routing_configuration(self):
        configs=(
            {'app_secret':b'x'},
            {'index_key':b'y'},
            {'data_keys':{'clinic-a':b'A'*32}},
            {'clinic_phone_ids':{'clinic-a':PHONES['clinic-a'],
                                'clinic-b':PHONES['clinic-a']}},
            {'data_keys':{'clinic-a':b'A'*32,'clinic-b':b'A'*32}},
            {'retention_days':0},
        )
        base=dict(app_secret=SECRET,index_key=INDEX,
                  data_keys=KEYS,clinic_phone_ids=PHONES)
        for change in configs:
            with self.subTest(change=change),self.assertRaises(ValueError):
                WhatsAppEncryptedIngress(self.path,**{**base,**change})

    def test_16_expiry_quarantines_retention_decision_without_erasure(self):
        self.store(batch(messages=[mock_message()]))
        self.assertEqual(self.inbox.expire(now=NOW+timedelta(days=6)),0)
        self.assertEqual(len(self.row()),1)
        with self.assertRaisesRegex(RuntimeError,'supervised retention review'):
            self.inbox.expire(now=NOW+timedelta(days=7))
        self.assertEqual(len(self.row()),1)
        self.inbox=self.reopen()
        with self.assertRaisesRegex(RuntimeError,'supervised retention review'):
            self.inbox.expire(now=NOW+timedelta(days=8))
        self.assertEqual(len(self.row()),1)

    def test_17_counts_cannot_access_unconfigured_clinic(self):
        with self.assertRaises(PermissionError):
            self.inbox.counts('clinic-c')

    def test_18_concurrent_retries_have_one_durable_event(self):
        raw,sig=signed(batch(messages=[mock_message()]))
        with ThreadPoolExecutor(max_workers=6) as executor:
            outcomes=list(executor.map(
                lambda _:self.inbox.persist_signed(raw,sig,now=NOW),
                range(12)))
        self.assertEqual(sum(x['new_events'] for x in outcomes),1)
        self.assertEqual(len(self.row()),1)
        self.assertTrue(all(not x['provider_ack_allowed'] for x in outcomes))

    def test_19_status_identity_contains_timestamp(self):
        self.store(batch(statuses=[mock_status(stamp='1792590000')]))
        self.store(batch(statuses=[mock_status(stamp='1792590001')]))
        self.assertEqual(self.inbox.counts('clinic-a'),{'status':2})

    def test_20_no_internet_send_or_message_reply_method(self):
        for x in ('send','reply','post','handle_http','get_raw_patient_data'):
            self.assertFalse(hasattr(self.inbox,x))

    def test_21_duplicate_event_ids_within_one_signed_batch_fail(self):
        payload=batch(messages=[mock_message(),mock_message()])
        with self.assertRaises(ValueError):
            self.store(payload)
        self.assertEqual(self.row(),[])

    def test_22_no_plaintext_in_returned_summary(self):
        output=self.store(batch(messages=[mock_message()]))
        representation=json.dumps(output)
        self.assertNotIn(PII_MARKER,representation)
        self.assertNotIn('5511999999999',representation)
        self.assertNotIn('wamid.',representation)

    def test_23_reject_nonfinite_json_even_if_signed(self):
        raw=b'{"object":"whatsapp_business_account","entry":NaN}'
        sig='sha256='+hmac.new(SECRET,raw,hashlib.sha256).hexdigest()
        with self.assertRaises(ValueError):
            self.inbox.persist_signed(raw,sig,now=NOW)

    def test_24_duplicate_identity_other_clinic_independent(self):
        p1=batch(messages=[mock_message()],phone=PHONES['clinic-a'])
        p2=batch(messages=[mock_message()],phone=PHONES['clinic-b'])
        self.store(p1)
        self.store(p2)
        self.assertEqual(self.store(p1)['duplicates'],1)
        self.assertEqual(self.store(p2)['duplicates'],1)


    def test_25_base64_style_provider_ids_survive_encrypted_deduplication(self):
        provider_id='wamid.HBgLMTQxMjU1NTA4MjkVAgASGBQzQUNCNjk5RDUwNUZGMUZEM0VBRAA='
        event=batch(messages=[mock_message(event_id=provider_id)])
        self.assertEqual(self.store(event)['new_events'],1)
        self.assertEqual(self.store(event)['duplicates'],1)
        self.assertEqual(self.inbox.counts('clinic-a'),{'message':1})


if __name__=='__main__':
    unittest.main()
