"""Adversarial no-network Meta HTTP acceptance fixture correlation tests."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timedelta,timezone
import hashlib
import hmac
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from nexus_adaptacao.channel_presentation import MenuChoice,plan_interactive_menu
from nexus_adaptacao.demo_menu_reply_ledger import DemoMenuReplyLedger
from nexus_adaptacao.interactive_menu_context import seal_menu_context
from nexus_adaptacao.meta_cloud_interactive_draft import MetaCloudInteractiveBuilder
from nexus_adaptacao.meta_offline_active_poll_bridge import OfflineMetaActivePollBridge
from nexus_adaptacao.meta_offline_outbound_receipt import OfflineMetaReceiptReconciliation
from test_meta_offline_active_poll_bridge_20261021 import (
    META,SIGN,INDEX,PHONES,SENDER,OTHER,NOW,menu,signed_event
)

WORKER=b'fake-authenticated-http-worker-secret-32bytes-987'
PROVIDER='wamid.HBgLMTQxMjU1NTA4MjkVAgASGBQzQUNCNjk5RDUwNUZGMUZEM0VBRAA='
INTENT='send.demo.0001'


def mock_http_acceptance(*,recipient=SENDER,wamid=PROVIDER):
    return json.dumps({
        'messaging_product':'whatsapp',
        'contacts':[{'input':recipient,'wa_id':recipient}],
        'messages':[{'id':wamid}]},separators=(',',':')).encode()


class OfflineAcceptedPollTests(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)/'offline.sqlite'
        self.ledger=DemoMenuReplyLedger(self.path,digest_key=INDEX)
        self.bridge=OfflineMetaActivePollBridge(self.ledger,
            app_secret=META,clinic_phone_ids=PHONES,
            signing_secret=SIGN)
        self.sut=OfflineMetaReceiptReconciliation(
            self.bridge,local_worker_proof_key=WORKER)
        self.form=menu()
        self.token=self.seal()
        self.draft=self.make_draft()

    def seal(self,*,clinic='clinic-a',recipient=SENDER,form=None,at=NOW):
        return seal_menu_context(
            form if form is not None else self.form,clinic_id=clinic,
            contact_reference=recipient,issued_at=at,
            secret=SIGN,lifetime_seconds=180)

    def make_draft(self,*,clinic='clinic-a',recipient=SENDER,question=None,
                   choices=None,now=NOW+timedelta(seconds=1)):
        builder=MetaCloudInteractiveBuilder(
            clinic_id=clinic,phone_number_id=PHONES[clinic],api_version='v24.0')
        return builder.prepare(
            recipient=recipient,question=question or self.form['body'],
            choices=choices if choices is not None else (
                MenuChoice('day:1','Segunda'),MenuChoice('day:2','Terca')),
            now=now,last_verified_inbound_at=NOW-timedelta(minutes=2),
            contact_authorized=True)

    def prepare(self,*,clinic='clinic-a',recipient=SENDER,
                intent=INTENT,token=None,draft=None,form=None,
                at=NOW+timedelta(seconds=1)):
        return self.sut.register_mock_send_intent(
            clinic_id=clinic,intent_id=intent,recipient=recipient,
            token=token or self.token,menu=form or self.form,
            draft=draft or self.draft,now=at)

    def signature(self,raw,*,clinic='clinic-a',intent=INTENT,draft=None):
        payload_hash=self.sut._digest(
            'payload',clinic,(draft or self.draft).json_body())
        signed=b'\0'.join((b'nexus-meta-worker-fixture-v1',
            clinic.encode(),intent.encode(),payload_hash.encode(),raw))
        return hmac.new(WORKER,signed,hashlib.sha256).hexdigest()

    def acceptance(self,*,clinic='clinic-a',intent=INTENT,recipient=SENDER,
                   token=None,draft=None,form=None,raw=None,mac=None,
                   at=NOW+timedelta(seconds=2)):
        content=raw if raw is not None else mock_http_acceptance(recipient=recipient)
        return self.sut.record_trusted_mock_acceptance(
            clinic_id=clinic,intent_id=intent,recipient=recipient,
            token=token or self.token,menu=form or self.form,
            draft=draft or self.draft,raw_response=content,
            local_worker_mac=mac if mac is not None else self.signature(
                content,clinic=clinic,intent=intent,draft=draft),now=at)

    def test_01_registered_fixture_receipt_enables_mock_poll_binding_only(self):
        self.assertTrue(self.prepare()['mock_intent_registered'])
        result=self.acceptance()
        self.assertTrue(result['mock_receipt_correlated'])
        self.assertFalse(result['real_meta_acceptance_verified'])
        self.assertFalse(result['provider_delivery_confirmed'])
        self.assertFalse(result['patient_identity_verified'])
        self.assertEqual(result['messages_sent'],0)
        raw,sig=signed_event(outbound=PROVIDER)
        click=self.bridge.receive_signed_fictional_reply(
            raw,sig,menu=self.form,token=self.token,
            now=NOW+timedelta(seconds=3))
        self.assertTrue(click['first_reply_registered'])
        self.assertTrue(click['requires_second_click'])
        self.assertEqual(click['appointments_booked'],0)

    def test_02_without_registered_intent_response_is_rejected(self):
        with self.assertRaises(PermissionError):
            self.acceptance()
        self.assertEqual(self.ledger.count(clinic_id='clinic-a'),0)

    def test_03_invalid_worker_mac_is_rejected_without_menu_activation(self):
        self.prepare()
        with self.assertRaises(PermissionError):
            self.acceptance(mac='0'*64)
        raw,sig=signed_event(outbound=PROVIDER)
        with self.assertRaises(PermissionError):
            self.bridge.receive_signed_fictional_reply(
                raw,sig,token=self.token,menu=self.form,
                now=NOW+timedelta(seconds=3))

    def test_04_body_edit_after_local_mac_is_denied(self):
        self.prepare()
        original=mock_http_acceptance()
        mac=self.signature(original)
        altered=mock_http_acceptance(wamid='wamid.other.provider.message')
        with self.assertRaises(PermissionError):
            self.acceptance(raw=altered,mac=mac)

    def test_05_wrong_patient_receipt_is_rejected_even_with_worker_mac(self):
        self.prepare()
        raw=mock_http_acceptance(recipient=OTHER)
        with self.assertRaises(ValueError):
            self.acceptance(raw=raw)

    def test_06_clinic_mismatch_draft_prevents_creating_intent(self):
        with self.assertRaises(PermissionError):
            self.prepare(clinic='clinic-b')
        self.assertEqual(self.ledger.count(clinic_id='clinic-a'),0)

    def test_07_draft_with_different_menu_choice_is_rejected(self):
        bad=self.make_draft(
            choices=(MenuChoice('day:1','Segunda'),
                     MenuChoice('day:999','Terca')))
        with self.assertRaises(ValueError):
            self.prepare(draft=bad)

    def test_08_same_intent_cannot_be_reused_for_different_recipient(self):
        self.prepare()
        other_form=self.form
        other_token=self.seal(recipient=OTHER)
        other_draft=self.make_draft(recipient=OTHER)
        with self.assertRaises(PermissionError):
            self.prepare(token=other_token,recipient=OTHER,
                         draft=other_draft,form=other_form)
        self.assertTrue(self.acceptance()['mock_receipt_correlated'])

    def test_09_identical_prepared_intent_is_idempotent(self):
        self.prepare()
        self.assertFalse(self.prepare()['mock_intent_registered'])

    def test_10_same_token_cannot_create_second_intent(self):
        self.prepare()
        with self.assertRaises(PermissionError):
            self.prepare(intent='send.demo.another')

    def test_11_identical_mock_receipt_replay_is_idempotent(self):
        self.prepare()
        self.acceptance()
        again=self.acceptance()
        self.assertFalse(again['mock_receipt_correlated'])
        self.assertTrue(again['identical_mock_receipt_replayed'])

    def test_12_different_provider_receipt_after_acceptance_is_rejected(self):
        self.prepare()
        self.acceptance()
        altered=mock_http_acceptance(wamid='wamid.diff.message.1234')
        with self.assertRaises(PermissionError):
            self.acceptance(raw=altered)

    def test_13_two_intents_same_provider_id_are_isolated_and_denied(self):
        self.prepare()
        self.acceptance()
        token2=self.seal(recipient=OTHER)
        draft2=self.make_draft(recipient=OTHER)
        self.prepare(recipient=OTHER,intent='send.demo.0002',
                     token=token2,draft=draft2)
        raw=mock_http_acceptance(recipient=OTHER)
        with self.assertRaises(PermissionError):
            self.acceptance(intent='send.demo.0002',recipient=OTHER,
                            token=token2,draft=draft2,raw=raw)

    def test_14_restart_retains_receipt_and_active_poll(self):
        self.prepare()
        self.acceptance()
        self.ledger=DemoMenuReplyLedger(self.path,digest_key=INDEX)
        self.bridge=OfflineMetaActivePollBridge(
            self.ledger,app_secret=META,
            clinic_phone_ids=PHONES,signing_secret=SIGN)
        self.sut=OfflineMetaReceiptReconciliation(
            self.bridge,local_worker_proof_key=WORKER)
        self.assertTrue(self.acceptance()['identical_mock_receipt_replayed'])

    def test_15_simultaneous_retries_correlate_once(self):
        self.prepare()
        with ThreadPoolExecutor(max_workers=5) as pool:
            responses=list(pool.map(lambda _:self.acceptance(),range(8)))
        self.assertEqual(sum(o['mock_receipt_correlated'] for o in responses),1)
        self.assertTrue(all(not x['real_meta_acceptance_verified']
                            for x in responses))

    def test_16_response_after_poll_expiry_is_rejected(self):
        self.prepare()
        with self.assertRaises(ValueError):
            self.acceptance(at=NOW+timedelta(minutes=4))
        self.assertEqual(self.ledger.count(clinic_id='clinic-a'),0)

    def test_17_no_plaintext_phone_token_or_payload_in_sqlite(self):
        self.prepare()
        self.acceptance()
        database=self.path.read_bytes()
        for sensitive in (SENDER,self.token,PROVIDER,
                          self.draft.json_body().decode()):
            self.assertNotIn(sensitive.encode(),database)

    def test_18_unrecognized_or_conflicting_acceptance_response_is_rejected(self):
        self.prepare()
        cases=(b'{}',b'[]',b'not-json',
            b'{"messaging_product":"whatsapp","contacts":[],"messages":[]}',
            b'{"messaging_product":"whatsapp","contacts":NaN,"messages":[]}')
        for raw in cases:
            with self.subTest(raw=raw),self.assertRaises(ValueError):
                self.acceptance(raw=raw)
        self.assertEqual(self.ledger.count(clinic_id='clinic-a'),0)

    def test_19_no_network_or_send_or_billing_methods(self):
        self.prepare()
        self.acceptance()
        for name in ('send','post','deliver','book','ack_meta',
                     'bill_patient','confirm_booking'):
            self.assertFalse(hasattr(self.sut,name))

    def test_20_proof_key_cannot_equal_transport_or_menu_or_index_secret(self):
        for bad in (META,SIGN,INDEX,b'weak'):
            with self.subTest(key=bad),self.assertRaises(ValueError):
                OfflineMetaReceiptReconciliation(
                    self.bridge,local_worker_proof_key=bad)
