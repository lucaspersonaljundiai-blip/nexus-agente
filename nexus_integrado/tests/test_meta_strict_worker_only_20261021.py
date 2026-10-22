"""Strict OFFLINE Meta worker-only mode: prohibit legacy mock acceptance bypasses."""
from datetime import timedelta
import unittest

from nexus_adaptacao.meta_offline_active_poll_bridge import OfflineMetaActivePollBridge
from nexus_adaptacao.meta_offline_outbound_receipt import OfflineMetaReceiptReconciliation
from nexus_adaptacao.meta_offline_outbound_attempt import OfflineMetaOutboundAttemptGate
from nexus_adaptacao.meta_offline_fenced_receipt_worker import OfflineMetaFencedReceiptWorker
from test_meta_offline_fenced_receipt_worker_20261021 import (
    OfflineFencedMetaReceiptTests, NOW, META, SIGN, PHONES, WORKER,
    LEASE_KEY, CLINIC, WORKER_ID, SENDER, PROVIDER,
    INTENT, mock_http_acceptance,
)


class StrictMetaOnlyWorkerTests(OfflineFencedMetaReceiptTests):
    """Re-run full fenced-worker suite under strict mode + targeted guards."""

    def setUp(self):
        super().setUp()
        self.configure_strict()

    def configure_strict(self):
        self.bridge=OfflineMetaActivePollBridge(
            self.ledger,app_secret=META,
            clinic_phone_ids=PHONES,signing_secret=SIGN,
            strict_worker_only=True)
        self.receipts=OfflineMetaReceiptReconciliation(
            self.bridge,local_worker_proof_key=WORKER,
            strict_worker_only=True)
        self.gate=OfflineMetaOutboundAttemptGate(
            self.receipts,lease_digest_key=LEASE_KEY,
            allowlisted_workers={CLINIC:(WORKER_ID,'fictional-worker-02'),
                                 'clinic-b':('worker-other',)})
        self.worker=OfflineMetaFencedReceiptWorker(self.gate)

    def test_21_legacy_mock_outbound_binding_blocked_unconditionally(self):
        with self.assertRaises(PermissionError):
            self.bridge.register_fictional_outbound(
                clinic_id=CLINIC,sender_wa_id=SENDER,
                outbound_wamid=PROVIDER,
                token=self.token,menu=self.menu,
                now=NOW+timedelta(seconds=2))
        with self.ledger._db() as db:
            self.assertEqual(db.execute(
                'SELECT COUNT(*) FROM nexus_demo_menu_active').fetchone()[0],0)

    def test_22_legacy_mock_receipt_bypasses_are_blocked(self):
        self.prepare()
        with self.assertRaises(PermissionError):
            self.receipts.record_trusted_mock_acceptance(
                clinic_id=CLINIC,intent_id=INTENT,recipient=SENDER,
                token=self.token,menu=self.menu,draft=self.draft,
                raw_response=mock_http_acceptance(),
                local_worker_mac="0"*64,
                now=NOW+timedelta(seconds=2))
        with self.ledger._db() as db:
            self.assertEqual(db.execute(
                "SELECT state FROM nexus_meta_mock_outbound_intent"
            ).fetchone()[0],"prepared")

    def test_23_fenced_path_still_correlates_in_strict_mode(self):
        self.prepare()
        lease=self.claim()
        report=self.observe(lease)
        self.assertTrue(report['mock_acceptance_correlated_atomically'])
        self.assertEqual(self.state()['mock_acceptance_observed'],1)
        self.assertIsNone(self.claim())
        self.assertFalse(report['provider_acceptance_verified_in_real_world'])

    def test_24_bridge_and_receipt_strict_settings_must_match(self):
        with self.assertRaises(ValueError):
            OfflineMetaReceiptReconciliation(
                self.bridge,local_worker_proof_key=WORKER,
                strict_worker_only=False)
        permissive=OfflineMetaActivePollBridge(
            self.ledger,app_secret=META,clinic_phone_ids=PHONES,
            signing_secret=SIGN,strict_worker_only=False)
        with self.assertRaises(ValueError):
            OfflineMetaReceiptReconciliation(
                permissive,local_worker_proof_key=WORKER,
                strict_worker_only=True)

    def test_25_strict_flags_cannot_be_bypassed_with_truthy_values(self):
        with self.assertRaises(ValueError):
            OfflineMetaActivePollBridge(
                self.ledger,app_secret=META,
                clinic_phone_ids=PHONES,signing_secret=SIGN,
                strict_worker_only=1)
        with self.assertRaises(ValueError):
            OfflineMetaReceiptReconciliation(
                self.bridge,local_worker_proof_key=WORKER,
                strict_worker_only="true")

    def test_26_clinic_allowlist_still_applies_in_strict_mode(self):
        self.prepare()
        with self.assertRaises(PermissionError):
            self.claim(worker='unknown')
        with self.assertRaises(PermissionError):
            self.claim(clinic='clinic-b',worker=WORKER_ID)
        self.assertIsNotNone(self.claim())

    def test_27_strict_replay_both_legacy_paths_denied_after_success(self):
        self.prepare()
        lease=self.claim()
        self.observe(lease)
        with self.assertRaises(PermissionError):
            self.observe(lease)
        with self.assertRaises(PermissionError):
            self.bridge.register_fictional_outbound(
                clinic_id=CLINIC,sender_wa_id=SENDER,
                outbound_wamid=PROVIDER,token=self.token,menu=self.menu,
                now=NOW+timedelta(seconds=4))

    def test_28_manual_quarantine_cannot_be_bypassed_by_legacy_receipt(self):
        self.prepare()
        lease=self.claim()
        self.gate.finalize_local_attempt(
            lease=lease,now=NOW+timedelta(seconds=3),
            outcome="outcome_unknown")
        with self.assertRaises(PermissionError):
            self.receipts.record_trusted_mock_acceptance(
                clinic_id=CLINIC,intent_id=INTENT,recipient=SENDER,
                token=self.token,menu=self.menu,draft=self.draft,
                raw_response=mock_http_acceptance(),
                local_worker_mac='0'*64,
                now=NOW+timedelta(seconds=4))
        self.assertEqual(self.state()['requires_manual_review'],1)

    def test_29_new_strict_instance_preserves_database_fence(self):
        self.prepare()
        lease=self.claim()
        self.observe(lease)
        self.configure_strict()
        with self.assertRaises(PermissionError):
            self.observe(lease)
        with self.assertRaises(PermissionError):
            self.bridge.register_fictional_outbound(
                clinic_id=CLINIC,sender_wa_id=SENDER,
                outbound_wamid=PROVIDER,token=self.token,menu=self.menu,
                now=NOW+timedelta(seconds=4))
