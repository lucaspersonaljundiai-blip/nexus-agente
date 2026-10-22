"""Adversarial fixture-only tests of atomic Meta receipt / lease / menu binding.

Never makes network calls, creates bookings, or authorizes a live WhatsApp send.
"""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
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
from nexus_adaptacao.meta_offline_outbound_attempt import OfflineMetaOutboundAttemptGate
from nexus_adaptacao.meta_offline_fenced_receipt_worker import OfflineMetaFencedReceiptWorker
from test_meta_offline_outbound_receipt_20261021 import (
    NOW,META,SIGN,INDEX,PHONES,SENDER,OTHER,WORKER,PROVIDER,
    INTENT,mock_http_acceptance)
from test_meta_offline_active_poll_bridge_20261021 import signed_event

LEASE_KEY=b'F'*32
WORKER_ID='fictional-worker-01'
CLINIC='clinic-a'


class OfflineFencedMetaReceiptTests(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)/'fenced.sqlite'
        self.ledger=DemoMenuReplyLedger(self.path,digest_key=INDEX)
        self.bridge=OfflineMetaActivePollBridge(
            self.ledger,app_secret=META,
            clinic_phone_ids=PHONES,signing_secret=SIGN)
        self.receipts=OfflineMetaReceiptReconciliation(
            self.bridge,local_worker_proof_key=WORKER)
        self.gate=OfflineMetaOutboundAttemptGate(
            self.receipts,lease_digest_key=LEASE_KEY,
            allowlisted_workers={CLINIC:(WORKER_ID,'fictional-worker-02'),
                                 'clinic-b':('worker-other',)})
        self.worker=OfflineMetaFencedReceiptWorker(self.gate)
        self.options=(MenuChoice('day:1','Segunda'),MenuChoice('day:2','Terca'))
        self.menu=plan_interactive_menu('Qual dia?',self.options)
        self.token=self.seal()
        self.draft=self.make_draft()

    def seal(self,*,sender=SENDER,clinic=CLINIC,at=NOW,menu=None):
        return seal_menu_context(menu or self.menu,clinic_id=clinic,
            contact_reference=sender,issued_at=at,secret=SIGN,
            lifetime_seconds=180)

    def make_draft(self,*,clinic=CLINIC,recipient=SENDER,
                   options=None,now=NOW+timedelta(seconds=1),
                   question='Qual dia?'):
        return MetaCloudInteractiveBuilder(
            clinic_id=clinic,phone_number_id=PHONES[clinic],
            api_version='v24.0').prepare(
            recipient=recipient,question=question,
            choices=options or self.options,now=now,
            last_verified_inbound_at=NOW-timedelta(minutes=1),
            contact_authorized=True)

    def prepare(self,*,intent=INTENT,token=None,menu=None,draft=None,
                recipient=SENDER,now=NOW+timedelta(seconds=1),
                clinic=CLINIC):
        return self.receipts.register_mock_send_intent(
            clinic_id=clinic,intent_id=intent,recipient=recipient,
            token=token or self.token,menu=menu or self.menu,
            draft=draft or self.draft,now=now)

    def claim(self,*,intent=INTENT,clinic=CLINIC,
              now=NOW+timedelta(seconds=2),worker=WORKER_ID,
              seconds=60):
        return self.gate.claim_local_attempt(
            clinic_id=clinic,worker_id=worker,intent_id=intent,
            now=now,lease_seconds=seconds)

    def observe(self,lease,*,intent=INTENT,recipient=SENDER,
                token=None,menu=None,draft=None,raw=None,mac=None,
                now=NOW+timedelta(seconds=3)):
        response=raw if raw is not None else mock_http_acceptance(
            recipient=recipient)
        d=draft or self.draft
        clinic=lease.clinic_id
        payload_hash=self.receipts._digest('payload',clinic,d.json_body())
        authenticated=b'\0'.join((
            b'nexus-meta-worker-fixture-v1',clinic.encode(),
            intent.encode(),payload_hash.encode(),response))
        proof=(hmac.new(WORKER,authenticated,hashlib.sha256).hexdigest()
               if mac is None else mac)
        return self.worker.observe_mock_acceptance(
            lease=lease,intent_id=intent,recipient=recipient,
            token=token or self.token,menu=menu or self.menu,
            draft=d,raw_response=response,local_worker_mac=proof,now=now)

    def state(self,clinic=CLINIC):
        return self.gate.summary(clinic_id=clinic)

    def test_01_atomic_receipt_activates_menu_and_completes_lease(self):
        self.prepare()
        lease=self.claim()
        result=self.observe(lease)
        self.assertTrue(result['mock_acceptance_correlated_atomically'])
        self.assertFalse(result['requires_manual_review'])
        self.assertFalse(result['provider_acceptance_verified_in_real_world'])
        self.assertFalse(result['auto_retry_authorized'])
        self.assertEqual(result['messages_sent'],0)
        self.assertEqual(self.state()['mock_acceptance_observed'],1)
        self.assertIsNone(self.claim())
        raw,signature=signed_event(outbound=PROVIDER)
        reply=self.bridge.receive_signed_fictional_reply(
            raw,signature,menu=self.menu,token=self.token,
            now=NOW+timedelta(seconds=4))
        self.assertTrue(reply['first_reply_registered'])
        self.assertEqual(reply['appointments_booked'],0)

    def test_02_missing_worker_lease_cannot_activate_fictional_poll(self):
        self.prepare()
        lease=self.claim()
        with self.assertRaises(PermissionError):
            self.observe(replace(lease,secret='f'*48))
        self.assertEqual(self.state()['active_leases'],1)
        with self.ledger._db() as db:
            self.assertEqual(db.execute(
                'SELECT COUNT(*) FROM nexus_demo_menu_active').fetchone()[0],0)

    def test_03_replay_after_atomic_acceptance_is_blocked(self):
        self.prepare()
        lease=self.claim()
        self.observe(lease)
        with self.assertRaises(PermissionError):
            self.observe(lease)
        self.assertEqual(self.state()['mock_acceptance_observed'],1)

    def test_04_tampered_mock_receipt_mac_does_not_update_any_table(self):
        self.prepare()
        lease=self.claim()
        with self.assertRaises(PermissionError):
            self.observe(lease,mac='0'*64)
        self.assertEqual(self.state()['active_leases'],1)
        with self.ledger._db() as db:
            self.assertEqual(db.execute(
                'SELECT COUNT(*) FROM nexus_meta_mock_poll_context'
            ).fetchone()[0],0)

    def test_05_wrong_recipient_is_not_treated_as_provider_acceptance(self):
        self.prepare()
        lease=self.claim()
        with self.assertRaises(ValueError):
            self.observe(lease,raw=mock_http_acceptance(recipient=OTHER))
        self.assertEqual(self.state()['active_leases'],1)

    def test_06_wrong_signed_token_fails_before_atomic_write(self):
        self.prepare()
        lease=self.claim()
        other_token=self.seal(sender=OTHER)
        with self.assertRaises(PermissionError):
            self.observe(lease,token=other_token)
        self.assertEqual(self.state()['active_leases'],1)

    def test_07_unknown_intent_rejects_legitimate_lease(self):
        self.prepare()
        lease=self.claim()
        with self.assertRaises(PermissionError):
            self.observe(lease,intent='send.other.0001')
        self.assertEqual(self.state()['active_leases'],1)

    def test_08_expired_lease_becomes_quarantined_in_single_transaction(self):
        self.prepare()
        lease=self.claim(seconds=10)
        result=self.observe(lease,now=NOW+timedelta(seconds=12))
        self.assertTrue(result['requires_manual_review'])
        self.assertFalse(result['mock_acceptance_correlated_atomically'])
        self.assertEqual(self.state()['requires_manual_review'],1)
        self.assertIsNone(self.claim(now=NOW+timedelta(seconds=13)))
        with self.ledger._db() as db:
            self.assertEqual(db.execute(
                'SELECT COUNT(*) FROM nexus_demo_menu_active').fetchone()[0],0)

    def test_09_unknown_outcome_abandons_and_cannot_later_reconcile(self):
        self.prepare()
        lease=self.claim()
        self.gate.finalize_local_attempt(
            lease=lease,now=NOW+timedelta(seconds=3),
            outcome='outcome_unknown')
        with self.assertRaises(PermissionError):
            self.observe(lease)
        self.assertEqual(self.state()['requires_manual_review'],1)

    def test_10_claimed_elsewhere_cannot_forge_another_worker(self):
        self.prepare()
        lease=self.claim()
        with self.assertRaises(PermissionError):
            self.observe(replace(lease,worker_digest='0'*64))
        self.assertIsNone(self.claim(worker='fictional-worker-02'))
        self.assertEqual(self.state()['active_leases'],1)

    def test_11_concurrent_complete_calls_only_one_wins(self):
        self.prepare()
        lease=self.claim()
        def work(_):
            try:
                return self.observe(lease)['mock_acceptance_correlated_atomically']
            except PermissionError:
                return False
        with ThreadPoolExecutor(max_workers=5) as pool:
            results=list(pool.map(work,range(8)))
        self.assertEqual(sum(results),1)
        self.assertEqual(self.state()['mock_acceptance_observed'],1)
        with self.ledger._db() as db:
            self.assertEqual(db.execute(
                'SELECT COUNT(*) FROM nexus_meta_mock_poll_context'
            ).fetchone()[0],1)

    def test_12_replay_after_restart_stays_blocked(self):
        self.prepare()
        lease=self.claim()
        self.observe(lease)
        self.ledger=DemoMenuReplyLedger(self.path,digest_key=INDEX)
        self.bridge=OfflineMetaActivePollBridge(
            self.ledger,app_secret=META,
            clinic_phone_ids=PHONES,signing_secret=SIGN)
        self.receipts=OfflineMetaReceiptReconciliation(
            self.bridge,local_worker_proof_key=WORKER)
        self.gate=OfflineMetaOutboundAttemptGate(
            self.receipts,lease_digest_key=LEASE_KEY,
            allowlisted_workers={CLINIC:(WORKER_ID,)})
        self.worker=OfflineMetaFencedReceiptWorker(self.gate)
        with self.assertRaises(PermissionError):
            self.observe(lease)
        self.assertEqual(self.state()['mock_acceptance_observed'],1)

    def test_13_atomic_invalid_provider_wamid_never_commits(self):
        self.prepare()
        lease=self.claim()
        with self.assertRaises(ValueError):
            self.observe(lease,raw=mock_http_acceptance(wamid='untrusted'))
        self.assertEqual(self.state()['active_leases'],1)

    def test_14_another_tenant_receipt_not_authorized(self):
        self.prepare()
        lease=self.claim()
        foreign=self.make_draft(clinic='clinic-b')
        with self.assertRaises(PermissionError):
            self.observe(lease,draft=foreign)
        self.assertEqual(self.state()['active_leases'],1)

    def test_15_a_newer_menu_can_supersede_old_after_first_commit(self):
        self.prepare()
        lease=self.claim()
        self.observe(lease)
        next_token=self.seal(at=NOW+timedelta(seconds=4))
        next_intent='send.demo.newer'
        next_draft=self.make_draft(now=NOW+timedelta(seconds=5))
        self.prepare(intent=next_intent,token=next_token,
            draft=next_draft,now=NOW+timedelta(seconds=5))
        next_lease=self.claim(intent=next_intent,
            now=NOW+timedelta(seconds=6))
        newer=self.observe(next_lease,intent=next_intent,
            token=next_token,draft=next_draft,
            raw=mock_http_acceptance(wamid='wamid.newer.message.1234'),
            now=NOW+timedelta(seconds=7))
        self.assertTrue(newer['mock_acceptance_correlated_atomically'])
        raw,sig=signed_event(outbound=PROVIDER)
        with self.assertRaises(PermissionError):
            self.bridge.receive_signed_fictional_reply(
                raw,sig,menu=self.menu,token=self.token,
                now=NOW+timedelta(seconds=8))

    def test_16_a_previous_provider_id_cannot_be_reused_for_another_contact(self):
        self.prepare()
        lease=self.claim()
        self.observe(lease)
        new_sender=OTHER
        second_token=self.seal(sender=new_sender,at=NOW+timedelta(seconds=4))
        second_draft=self.make_draft(recipient=new_sender,
            now=NOW+timedelta(seconds=5))
        intent='send.other.0001'
        self.prepare(intent=intent,token=second_token,
            draft=second_draft,recipient=new_sender,
            now=NOW+timedelta(seconds=5))
        second_lease=self.claim(intent=intent,
            now=NOW+timedelta(seconds=6))
        with self.assertRaises(PermissionError):
            self.observe(second_lease,intent=intent,
                token=second_token,draft=second_draft,
                recipient=new_sender,now=NOW+timedelta(seconds=7))
        self.assertEqual(self.state()['active_leases'],1)
        with self.ledger._db() as db:
            self.assertEqual(db.execute(
                'SELECT COUNT(*) FROM nexus_meta_mock_poll_context'
            ).fetchone()[0],1)

    def test_17_list_reply_is_not_a_booking(self):
        choices=tuple(MenuChoice(f'slot:{i}',str(i)) for i in range(4))
        display=plan_interactive_menu("Qual horario?",choices)
        token=self.seal(menu=display)
        draft=self.make_draft(options=choices,question="Qual horario?")
        self.prepare(token=token,menu=display,draft=draft)
        lease=self.claim()
        result=self.observe(lease,menu=display,token=token,draft=draft)
        self.assertTrue(result['mock_acceptance_correlated_atomically'])
        raw,sig=signed_event(outbound=PROVIDER,
            kind='list_reply',choice='slot:1')
        got=self.bridge.receive_signed_fictional_reply(
            raw,sig,menu=display,token=token,
            now=NOW+timedelta(seconds=4))
        self.assertTrue(got['requires_second_click'])
        self.assertEqual(got['appointments_booked'],0)

    def test_18_only_pseudonymous_hashes_in_sqlite(self):
        self.prepare()
        lease=self.claim()
        self.observe(lease)
        content=self.path.read_bytes()
        for item in (SENDER,self.token,PROVIDER,INTENT,lease.secret,
                     self.draft.json_body().decode()):
            self.assertNotIn(item.encode(),content)

    def test_19_second_finalization_path_cannot_reuse_consumed_lease(self):
        self.prepare()
        lease=self.claim()
        self.observe(lease)
        with self.assertRaises(PermissionError):
            self.gate.finalize_local_attempt(
                lease=lease,outcome='accepted_recorded',
                now=NOW+timedelta(seconds=4))

    def test_20_no_real_network_send_or_patient_identity_claim(self):
        self.prepare()
        lease=self.claim()
        result=self.observe(lease)
        self.assertFalse(result['provider_acceptance_verified_in_real_world'])
        self.assertEqual(result['messages_sent'],0)
        self.assertEqual(result['appointments_booked'],0)
        self.assertFalse(result['provider_ack_allowed'])
        for method in ('send','post','ack_meta','book','bill_patient'):
            self.assertFalse(hasattr(self.worker,method))
