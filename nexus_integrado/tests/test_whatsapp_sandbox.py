"""Offline WhatsApp adapter tests: no network, phone number or real patient data."""
from datetime import timedelta
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import hashlib
import hmac
import json
import sqlite3
import tempfile
import unittest

from nexus_adaptacao.cascade import CascadeEngine
from nexus_adaptacao.durable_agenda import DurableAgenda
from nexus_adaptacao.operational_safety import OperationalSafety, OperationsPaused
from nexus_adaptacao.whatsapp_sandbox import WhatsAppSandbox
from test_cascade import NOW, original

KEY = b'example-32-byte-secret-for-local-unit-tests-ONLY'
PHONE = '11223344556677'


class WhatsAppSandboxTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / 'nexus.sqlite'
        self.engine = CascadeEngine(DurableAgenda.create(self.path, 'clinic-a', original()),
                                    refresh=lambda _:None, hold_uncertain_delivery=True)
        self.engine.cancel('ba', now=NOW)
        self.lease = self.engine.claim_outbox(now=NOW)[0]
        self.bridge = WhatsAppSandbox(self.path,'clinic-a',phone_number_id=PHONE,app_secret=KEY)

    def mock(self):
        return self.bridge.mock_handoff(offer_id=self.lease.offer_id,
                claim_token=self.lease.claim_token,now=NOW)

    def callback(self, mock_id, status='sent', at=NOW):
        raw,signature=self.bridge.signed_status_fixture(
            mock_message_id=mock_id,status=status,timestamp=int(at.timestamp()))
        return self.bridge.receive_status_fixture(raw,signature,now=at)

    def test_local_handoff_and_status_do_not_send(self):
        result=self.mock()
        self.assertEqual(result['messages_sent'],0)
        self.assertFalse(result['external_provider_called'])
        self.assertEqual(self.engine.outbox_status(now=NOW),{'handed_off':1})
        self.assertEqual(self.bridge.stats()['states'],{'mock_handoff':1})
        self.assertEqual(self.callback(result['mock_message_id'])['recorded'],1)
        self.assertEqual(self.bridge.stats()['states'],{'sent':1})

    def test_identical_handoff_is_idempotent_after_restart(self):
        first=self.mock()
        other=WhatsAppSandbox(self.path,'clinic-a',phone_number_id=PHONE,app_secret=KEY)
        second=other.mock_handoff(offer_id=self.lease.offer_id,
                                 claim_token=self.lease.claim_token,now=NOW)
        self.assertTrue(second['already_recorded'])
        self.assertEqual(first['mock_message_id'],second['mock_message_id'])
        with sqlite3.connect(self.path) as con:
            self.assertEqual(con.execute('SELECT COUNT(*) FROM whatsapp_mock_handoffs').fetchone()[0],1)

    def test_wrong_lease_never_reuses_old_record(self):
        self.mock()
        with self.assertRaises(ValueError):
            self.bridge.mock_handoff(offer_id=self.lease.offer_id,claim_token='wrong',now=NOW)

    def test_expired_lease_rejected_without_side_effects(self):
        with self.assertRaises(ValueError):
            self.bridge.mock_handoff(offer_id=self.lease.offer_id,
                claim_token=self.lease.claim_token,now=NOW+timedelta(minutes=3))
        self.assertEqual(self.bridge.stats()['states'],{})

    def test_paused_clinic_refuses_new_handoff(self):
        OperationalSafety(self.path,'clinic-a').pause(reason='manual_pause',now=NOW)
        with self.assertRaises(OperationsPaused):
            self.mock()
        self.assertEqual(self.bridge.stats()['states'],{})

    def test_consent_revoked_before_handoff(self):
        with self.engine.agenda.lock:
            patient=self.engine.agenda.patients[self.lease.patient_token]
            self.engine.agenda.patients[self.lease.patient_token]=replace(patient,contact_authorized=False)
        with self.assertRaises(ValueError):
            self.mock()
        self.assertEqual(self.bridge.stats()['states'],{})

    def test_signature_rejects_modified_raw_bytes(self):
        msg=self.mock()['mock_message_id']
        raw,sig=self.bridge.signed_status_fixture(mock_message_id=msg,status='sent',
                                                  timestamp=int(NOW.timestamp()))
        with self.assertRaises(PermissionError):
            self.bridge.receive_status_fixture(raw+b' ',sig,now=NOW)
        self.assertEqual(self.bridge.stats()['states'],{'mock_handoff':1})

    def test_missing_and_malformed_signatures(self):
        msg=self.mock()['mock_message_id']
        raw,sig=self.bridge.signed_status_fixture(mock_message_id=msg,status='sent',
                                                  timestamp=int(NOW.timestamp()))
        for candidate in ('',sig.upper(),sig[:-1]+('0' if sig[-1]!='0' else '1'),'sha1='+sig[7:]):
            with self.subTest(candidate=candidate):
                with self.assertRaises(PermissionError):
                    self.bridge.receive_status_fixture(raw,candidate,now=NOW)

    def test_signed_duplicate_status_keys_do_not_advance_delivery(self):
        msg=self.mock()['mock_message_id']
        raw,_=self.bridge.signed_status_fixture(
            mock_message_id=msg,status='delivered',timestamp=int(NOW.timestamp()))
        for before,after in [
            (b'"status":"delivered"',b'"status":"read","status":"delivered"'),
            (b'"phone_number_id":"'+PHONE.encode()+b'"',
             b'"phone_number_id":"000000000000","phone_number_id":"'+PHONE.encode()+b'"'),
            (b'"object":"whatsapp_business_account"',
             b'"object":"other","object":"whatsapp_business_account"'),
        ]:
            with self.subTest(field=before):
                self.assertIn(before,raw)
                changed=raw.replace(before,after,1)
                sig='sha256='+hmac.new(KEY,changed,hashlib.sha256).hexdigest()
                with self.assertRaises(ValueError):
                    self.bridge.receive_status_fixture(changed,sig,now=NOW)
                self.assertEqual(self.bridge.stats()['states'],{'mock_handoff':1})

    def test_signed_duplicate_status_metadata_does_not_create_receipt(self):
        msg=self.mock()['mock_message_id']
        raw,_=self.bridge.signed_status_fixture(
            mock_message_id=msg,status='sent',timestamp=int(NOW.timestamp()))
        before=b'"metadata":{'
        self.assertIn(before,raw)
        changed=raw.replace(before,b'"metadata":{},"metadata":{',1)
        sig='sha256='+hmac.new(KEY,changed,hashlib.sha256).hexdigest()
        with self.assertRaises(ValueError):
            self.bridge.receive_status_fixture(changed,sig,now=NOW)
        self.assertEqual(self.bridge.stats()['states'],{'mock_handoff':1})

    def test_duplicate_callback_deduplicated_after_restart(self):
        msg=self.mock()['mock_message_id']
        self.assertEqual(self.callback(msg)['recorded'],1)
        other=WhatsAppSandbox(self.path,'clinic-a',phone_number_id=PHONE,app_secret=KEY)
        raw,sig=other.signed_status_fixture(mock_message_id=msg,status='sent',
                                            timestamp=int(NOW.timestamp()))
        self.assertEqual(other.receive_status_fixture(raw,sig,now=NOW)['duplicates'],1)
        self.assertEqual(other.stats()['states'],{'sent':1})

    def test_out_of_order_cannot_downgrade_delivered_read(self):
        msg=self.mock()['mock_message_id']
        self.callback(msg,'sent',NOW)
        self.callback(msg,'read',NOW+timedelta(seconds=3))
        self.assertEqual(self.callback(msg,'delivered',NOW+timedelta(seconds=5))['unchanged'],1)
        self.assertEqual(self.callback(msg,'failed',NOW+timedelta(seconds=6))['unchanged'],1)
        self.assertEqual(self.bridge.stats()['states'],{'read':1})

    def test_fail_receipt_is_terminal_in_sandbox(self):
        msg=self.mock()['mock_message_id']
        self.callback(msg,'failed',NOW)
        self.assertEqual(self.callback(msg,'delivered',NOW+timedelta(seconds=2))['unchanged'],1)
        self.assertEqual(self.bridge.stats()['states'],{'failed':1})

    def test_invalid_timestamp_fails_without_writing(self):
        msg=self.mock()['mock_message_id']
        raw,sig=self.bridge.signed_status_fixture(mock_message_id=msg,status='sent',
                                timestamp=int((NOW-timedelta(days=10)).timestamp()))
        with self.assertRaises(ValueError):
            self.bridge.receive_status_fixture(raw,sig,now=NOW)
        self.assertEqual(self.bridge.stats()['states'],{'mock_handoff':1})

    def test_wrong_channel_rejected_even_with_correct_signature(self):
        msg=self.mock()['mock_message_id']
        other=WhatsAppSandbox(self.path,'clinic-a',phone_number_id='998877665544',app_secret=KEY)
        raw,sig=other.signed_status_fixture(mock_message_id=msg,status='sent',
                                            timestamp=int(NOW.timestamp()))
        with self.assertRaises(PermissionError):
            self.bridge.receive_status_fixture(raw,sig,now=NOW)
        self.assertEqual(self.bridge.stats()['states'],{'mock_handoff':1})

    def test_unrecognized_provider_id_rejected(self):
        self.mock()
        raw,sig=self.bridge.signed_status_fixture(mock_message_id='mock.wamid.'+'c'*32,
                                        status='sent',timestamp=int(NOW.timestamp()))
        with self.assertRaises(LookupError):
            self.bridge.receive_status_fixture(raw,sig,now=NOW)
        self.assertEqual(self.bridge.stats()['states'],{'mock_handoff':1})

    def test_inbound_patient_messages_not_silently_consumed(self):
        msg=self.mock()['mock_message_id']
        raw,_=self.bridge.signed_status_fixture(mock_message_id=msg,status='sent',
                                               timestamp=int(NOW.timestamp()))
        document=json.loads(raw)
        document['entry'][0]['changes'][0]['value']['messages']=[{'type':'text','text':{'body':'PRIVATE'}}]
        body=json.dumps(document).encode()
        sig='sha256='+hmac.new(KEY,body,hashlib.sha256).hexdigest()
        with self.assertRaises(ValueError):
            self.bridge.receive_status_fixture(body,sig,now=NOW)
        self.assertEqual(self.bridge.stats()['states'],{'mock_handoff':1})
        with sqlite3.connect(self.path) as con:
            self.assertNotIn('PRIVATE',str(con.execute('SELECT * FROM whatsapp_mock_receipts').fetchall()))

    def test_batch_atomicity_on_unrecognized_id(self):
        msg=self.mock()['mock_message_id']
        raw,_=self.bridge.signed_status_fixture(mock_message_id=msg,status='sent',
                                               timestamp=int(NOW.timestamp()))
        doc=json.loads(raw)
        statuses=doc['entry'][0]['changes'][0]['value']['statuses']
        statuses.append({'id':'mock.wamid.'+'e'*32,'status':'read','timestamp':str(int(NOW.timestamp()))})
        body=json.dumps(doc).encode()
        sig='sha256='+hmac.new(KEY,body,hashlib.sha256).hexdigest()
        with self.assertRaises(LookupError):
            self.bridge.receive_status_fixture(body,sig,now=NOW)
        self.assertEqual(self.bridge.stats()['states'],{'mock_handoff':1})

    def test_isolated_other_clinic_does_not_see_messages(self):
        msg=self.mock()['mock_message_id']
        DurableAgenda.create(self.path,'clinic-b',original())
        other=WhatsAppSandbox(self.path,'clinic-b',phone_number_id=PHONE,app_secret=KEY)
        self.assertEqual(other.stats()['states'],{})
        raw,sig=self.bridge.signed_status_fixture(mock_message_id=msg,status='read',
                                                  timestamp=int(NOW.timestamp()))
        with self.assertRaises(LookupError):
            other.receive_status_fixture(raw,sig,now=NOW)
        self.assertEqual(self.bridge.stats()['states'],{'mock_handoff':1})

    def test_parallel_duplicate_mock_calls_one_row(self):
        def run(_):
            return WhatsAppSandbox(self.path,'clinic-a',phone_number_id=PHONE,
                app_secret=KEY).mock_handoff(offer_id=self.lease.offer_id,
                                           claim_token=self.lease.claim_token,now=NOW)
        with ThreadPoolExecutor(max_workers=5) as pool:
            results=list(pool.map(run,range(8)))
        self.assertEqual(len({x['mock_message_id'] for x in results}),1)
        self.assertEqual(sum(not x['already_recorded'] for x in results),1)

    def test_parallel_receipts_do_not_duplicate(self):
        msg=self.mock()['mock_message_id']
        raw,sig=self.bridge.signed_status_fixture(mock_message_id=msg,status='delivered',
                                                  timestamp=int(NOW.timestamp()))
        def call(_):
            return WhatsAppSandbox(self.path,'clinic-a',phone_number_id=PHONE,
                                   app_secret=KEY).receive_status_fixture(raw,sig,now=NOW)
        with ThreadPoolExecutor(max_workers=5) as pool:
            results=list(pool.map(call,range(7)))
        self.assertEqual(sum(x['recorded'] for x in results),1)
        self.assertEqual(sum(x['duplicates'] for x in results),6)

    def test_secret_and_private_fields_not_saved(self):
        self.mock()
        with sqlite3.connect(self.path) as con:
            rows=con.execute('SELECT * FROM whatsapp_mock_handoffs').fetchall()
        self.assertEqual(len(rows),1)
        self.assertEqual(len(rows[0]),8)  # fixed schema, no patient column
        self.assertNotIn(KEY.decode(),str(rows))
        self.assertNotIn(self.lease.claim_token,str(rows))
        self.assertEqual(rows[0][3],hashlib.sha256(self.lease.claim_token.encode()).hexdigest())

    def test_bad_configuration_rejected(self):
        with self.assertRaises(ValueError):
            WhatsAppSandbox(self.path,'clinic-a',phone_number_id='123',app_secret=KEY)
        with self.assertRaises(ValueError):
            WhatsAppSandbox(self.path,'clinic-a',phone_number_id=PHONE,app_secret=b'weak')
        with self.assertRaises(ValueError):
            WhatsAppSandbox(self.path,'not-a-clinic',phone_number_id=PHONE,app_secret=KEY)
