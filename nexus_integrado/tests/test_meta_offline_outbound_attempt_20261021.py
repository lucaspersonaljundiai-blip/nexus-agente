"""Offline Meta outbound attempt fences: synthetic never-send regression tests."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime,timedelta,timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from nexus_adaptacao.channel_presentation import MenuChoice,plan_interactive_menu
from nexus_adaptacao.demo_menu_reply_ledger import DemoMenuReplyLedger
from nexus_adaptacao.interactive_menu_context import seal_menu_context
from nexus_adaptacao.meta_cloud_interactive_draft import MetaCloudInteractiveBuilder
from nexus_adaptacao.meta_offline_active_poll_bridge import OfflineMetaActivePollBridge
from nexus_adaptacao.meta_offline_outbound_receipt import OfflineMetaReceiptReconciliation
from nexus_adaptacao.meta_offline_outbound_attempt import (
    OfflineMetaOutboundAttemptGate,OfflineMetaOutboundLease)
from test_meta_offline_outbound_receipt_20261021 import (
    NOW,META,SIGN,INDEX,PHONES,SENDER,WORKER,PROVIDER,
    INTENT,mock_http_acceptance)
import hashlib
import hmac

LEASE_KEY=b'G'*32
CLINIC='clinic-a'
WORKER_ID='fake-worker-01'


class OfflineMetaAttemptGateTests(unittest.TestCase):
    def setUp(self):
        temp=TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path=Path(temp.name)/'offline-attempt.sqlite'
        self.ledger=DemoMenuReplyLedger(self.path,digest_key=INDEX)
        self.bridge=OfflineMetaActivePollBridge(self.ledger,
            app_secret=META,clinic_phone_ids=PHONES,
            signing_secret=SIGN)
        self.receipts=OfflineMetaReceiptReconciliation(
            self.bridge,local_worker_proof_key=WORKER)
        self.gate=OfflineMetaOutboundAttemptGate(
            self.receipts,lease_digest_key=LEASE_KEY,
            allowlisted_workers={'clinic-a':(WORKER_ID,'fake-worker-02'),
                                 'clinic-b':('other-worker',)})
        self.menu=plan_interactive_menu("Qual dia?",(
            MenuChoice('day:1','Segunda'),MenuChoice('day:2','Terca')))
        self.token=seal_menu_context(
            self.menu,clinic_id=CLINIC,contact_reference=SENDER,
            issued_at=NOW,secret=SIGN)
        self.draft=MetaCloudInteractiveBuilder(
            clinic_id=CLINIC,phone_number_id=PHONES[CLINIC],
            api_version='v24.0').prepare(
            recipient=SENDER,question="Qual dia?",
            choices=(MenuChoice('day:1','Segunda'),
                     MenuChoice('day:2','Terca')),
            last_verified_inbound_at=NOW-timedelta(minutes=1),
            contact_authorized=True,now=NOW+timedelta(seconds=1))

    def prepare(self):
        return self.receipts.register_mock_send_intent(
            clinic_id=CLINIC,intent_id=INTENT,recipient=SENDER,
            token=self.token,menu=self.menu,draft=self.draft,
            now=NOW+timedelta(seconds=1))

    def claim(self,*,at=NOW+timedelta(seconds=2),worker=WORKER_ID,
              clinic=CLINIC,intent=INTENT,duration=60):
        return self.gate.claim_local_attempt(
            clinic_id=clinic,worker_id=worker,intent_id=intent,
            now=at,lease_seconds=duration)

    def fixture_receipt(self):
        raw=mock_http_acceptance()
        payload_hash=self.receipts._digest(
            'payload',CLINIC,self.draft.json_body())
        record=b'\0'.join((
            b'nexus-meta-worker-fixture-v1',CLINIC.encode(),
            INTENT.encode(),payload_hash.encode(),raw))
        mac=hmac.new(WORKER,record,hashlib.sha256).hexdigest()
        return self.receipts.record_trusted_mock_acceptance(
            clinic_id=CLINIC,intent_id=INTENT,recipient=SENDER,
            token=self.token,menu=self.menu,draft=self.draft,
            raw_response=raw,local_worker_mac=mac,
            now=NOW+timedelta(seconds=3))

    def finalize(self,lease,*,at=NOW+timedelta(seconds=4),
                 outcome='outcome_unknown'):
        return self.gate.finalize_local_attempt(
            lease=lease,now=at,outcome=outcome)

    def test_01_requires_durable_prepared_intent(self):
        with self.assertRaises(PermissionError):
            self.claim()
        self.assertEqual(self.gate.summary(clinic_id=CLINIC)['active_leases'],0)

    def test_02_first_claim_is_one_only_with_secret_redacted(self):
        self.prepare()
        lease=self.claim()
        self.assertIsInstance(lease,OfflineMetaOutboundLease)
        self.assertNotIn(lease.secret,repr(lease))
        self.assertNotIn(INTENT,repr(lease))
        self.assertIsNone(self.claim())
        self.assertEqual(self.gate.summary(clinic_id=CLINIC)['active_leases'],1)

    def test_03_two_workers_cannot_claim_same_intent(self):
        self.prepare()
        first=self.claim()
        self.assertIsNotNone(first)
        self.assertIsNone(self.claim(worker='fake-worker-02'))

    def test_04_concurrent_claims_produce_single_lease(self):
        self.prepare()
        with ThreadPoolExecutor(max_workers=5) as pool:
            leases=list(pool.map(lambda _:self.claim(),range(10)))
        self.assertEqual(sum(x is not None for x in leases),1)
        self.assertEqual(self.gate.summary(clinic_id=CLINIC)['active_leases'],1)

    def test_05_expiry_quarantines_without_reassignment(self):
        self.prepare()
        lease=self.claim(duration=10)
        self.assertIsNone(self.claim(at=NOW+timedelta(seconds=12)))
        states=self.gate.summary(clinic_id=CLINIC)
        self.assertEqual(states['requires_manual_review'],1)
        self.assertEqual(states['active_leases'],0)
        self.assertFalse(states['auto_retry_authorized'])
        self.assertIsNone(self.claim(at=NOW+timedelta(seconds=30)))

    def test_06_unknown_outcome_requires_manual_review(self):
        self.prepare()
        lease=self.claim()
        result=self.finalize(lease)
        self.assertTrue(result['requires_manual_review'])
        self.assertFalse(result['auto_retry_authorized'])
        self.assertIsNone(self.claim())
        self.assertEqual(self.gate.summary(clinic_id=CLINIC)['requires_manual_review'],1)

    def test_07_local_receipt_observed_requires_durable_acceptance(self):
        self.prepare()
        lease=self.claim()
        result=self.finalize(lease,outcome='accepted_recorded')
        self.assertTrue(result['requires_manual_review'])
        self.assertFalse(result['mock_acceptance_observed'])
        self.assertEqual(self.gate.summary(clinic_id=CLINIC)['requires_manual_review'],1)

    def test_08_after_synthetic_receipt_only_observation_is_marked(self):
        self.prepare()
        lease=self.claim()
        receipt=self.fixture_receipt()
        self.assertTrue(receipt['mock_receipt_correlated'])
        result=self.finalize(lease,outcome='accepted_recorded')
        self.assertTrue(result['mock_acceptance_observed'])
        self.assertFalse(result['requires_manual_review'])
        self.assertEqual(result['messages_sent'],0)
        self.assertEqual(result['appointments_booked'],0)
        self.assertEqual(self.gate.summary(clinic_id=CLINIC)['mock_acceptance_observed'],1)

    def test_09_reused_lease_does_not_finalize_twice(self):
        self.prepare()
        lease=self.claim()
        self.fixture_receipt()
        self.finalize(lease,outcome='accepted_recorded')
        with self.assertRaises(PermissionError):
            self.finalize(lease,outcome='accepted_recorded')

    def test_10_fake_secret_and_wrong_worker_are_denied(self):
        self.prepare()
        lease=self.claim()
        for forged in (replace(lease,secret='x'*50),
                       replace(lease,worker_digest='a'*64),
                       replace(lease,clinic_id='clinic-b')):
            with self.subTest(forged=repr(forged)),self.assertRaises(PermissionError):
                self.finalize(forged)
        self.assertEqual(self.gate.summary(clinic_id=CLINIC)['active_leases'],1)

    def test_11_expired_lease_cannot_complete_even_after_receipt(self):
        self.prepare()
        lease=self.claim(duration=10)
        self.fixture_receipt()
        with self.assertRaises(PermissionError):
            self.finalize(lease,at=NOW+timedelta(seconds=12),
                          outcome='accepted_recorded')
        self.assertEqual(self.gate.summary(clinic_id=CLINIC)['requires_manual_review'],1)

    def test_12_restart_does_not_reset_lease_or_quarantine(self):
        self.prepare()
        self.claim(duration=10)
        self.ledger=DemoMenuReplyLedger(self.path,digest_key=INDEX)
        self.bridge=OfflineMetaActivePollBridge(
            self.ledger,app_secret=META,
            clinic_phone_ids=PHONES,signing_secret=SIGN)
        self.receipts=OfflineMetaReceiptReconciliation(
            self.bridge,local_worker_proof_key=WORKER)
        self.gate=OfflineMetaOutboundAttemptGate(
            self.receipts,lease_digest_key=LEASE_KEY,
            allowlisted_workers={CLINIC:(WORKER_ID,)})
        self.assertIsNone(self.claim(at=NOW+timedelta(seconds=12)))
        self.assertEqual(self.gate.summary(clinic_id=CLINIC)['requires_manual_review'],1)

    def test_13_cross_clinic_or_unlisted_worker_denied(self):
        self.prepare()
        for clinic,worker in (('clinic-b',WORKER_ID),
                              (CLINIC,'unknown-worker'),
                              ('clinic-c',WORKER_ID)):
            with self.subTest(clinic=clinic),self.assertRaises(PermissionError):
                self.claim(clinic=clinic,worker=worker)
        self.assertIsNotNone(self.claim())

    def test_14_invalid_lease_duration_and_naive_clocks(self):
        self.prepare()
        for n in (0,9,301,True,60.0,'60'):
            with self.subTest(seconds=n),self.assertRaises(ValueError):
                self.claim(duration=n)
        with self.assertRaises(ValueError):
            self.claim(at=NOW.replace(tzinfo=None))

    def test_15_garbage_outcome_or_lease_denied(self):
        self.prepare()
        lease=self.claim()
        with self.assertRaises(TypeError):
            self.finalize(object())
        with self.assertRaises(ValueError):
            self.finalize(lease,outcome='send_again')
        self.assertEqual(self.gate.summary(clinic_id=CLINIC)['active_leases'],1)

    def test_16_worker_key_must_be_separate_and_strong(self):
        for key in (b'weak',META,SIGN,INDEX,WORKER,True):
            with self.subTest(key=repr(key)),self.assertRaises(ValueError):
                OfflineMetaOutboundAttemptGate(
                    self.receipts,lease_digest_key=key,
                    allowlisted_workers={CLINIC:(WORKER_ID,)})

    def test_17_no_plaintext_worker_or_intent_or_patient_in_db(self):
        self.prepare()
        lease=self.claim()
        raw=self.path.read_bytes()
        for sensitive in (INTENT,SENDER,WORKER_ID,lease.secret,
                          self.token):
            self.assertNotIn(sensitive.encode(),raw)
        self.assertEqual(self.gate.summary(clinic_id=CLINIC)['messages_sent'],0)

    def test_18_no_transport_or_production_dispatch_methods(self):
        for method in ('send','post','retry','requeue','ack_meta',
                       'book','send_whatsapp'):
            self.assertFalse(hasattr(self.gate,method))
        self.assertFalse(self.gate.summary(clinic_id=CLINIC)['auto_retry_authorized'])

    def test_19_accepted_intent_is_not_claimed_again(self):
        self.prepare()
        self.fixture_receipt()
        self.assertIsNone(self.claim())
        self.assertEqual(self.gate.summary(clinic_id=CLINIC)['active_leases'],0)

    def test_20_observation_without_retained_lease_is_rejected(self):
        self.prepare()
        lease=self.claim()
        self.finalize(lease,outcome='outcome_unknown')
        self.fixture_receipt()
        with self.assertRaises(PermissionError):
            self.finalize(lease,outcome='accepted_recorded')
        self.assertEqual(self.gate.summary(clinic_id=CLINIC)['requires_manual_review'],1)
