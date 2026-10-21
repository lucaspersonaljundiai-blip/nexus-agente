"""Fenced, encrypted WhatsApp local reviewer: fictional fixtures only.

No real Meta calls, patient handling, ACK or appointment processing.
"""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import sqlite3
import unittest

from nexus_adaptacao.meta_encrypted_preproduction_inbox import WhatsAppEncryptedIngress
from nexus_adaptacao.meta_encrypted_preview_worker import EncryptedMetaPreviewWorker, EncryptedReviewLease
from test_meta_encrypted_preproduction_inbox_20261021 import (
    NOW, SECRET, INDEX, KEYS, PHONES, PII_MARKER,
    batch, mock_message, mock_status, signed
)


class EncryptedMetaPreviewWorkerTests(unittest.TestCase):
    def setUp(self):
        temp=TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path=Path(temp.name)/'inbox.sqlite'
        self.inbox=self.reopen()
        self.worker=EncryptedMetaPreviewWorker(self.inbox)

    def reopen(self, *, keys=KEYS):
        return WhatsAppEncryptedIngress(
            self.path,app_secret=SECRET,index_key=INDEX,
            data_keys=keys,clinic_phone_ids=PHONES)

    def save(self, payload):
        raw,signature=signed(payload)
        self.inbox.persist_signed(raw,signature,now=NOW)

    def setup_message(self):
        self.save(batch(messages=[mock_message()]))

    def claim(self,clinic='clinic-a',now=NOW):
        return self.worker.claim_next(clinic_id=clinic,now=now)

    def test_01_claims_one_encrypted_item_and_returns_no_pii(self):
        self.setup_message()
        lease=self.claim()
        self.assertIsInstance(lease,EncryptedReviewLease)
        self.assertEqual(lease.clinic_id,'clinic-a')
        self.assertNotIn('wamid.test',repr(lease))
        self.assertNotIn(PII_MARKER,repr(lease))
        self.assertNotIn(lease.lease_secret,repr(lease))
        self.assertNotIn(lease.event_ref,repr(lease))

    def test_02_active_claim_has_no_second_dispatch(self):
        self.setup_message()
        lease=self.claim()
        self.assertIsNone(self.claim())
        self.assertEqual(self.worker.summary(clinic_id='clinic-a')['leased'],1)
        self.assertEqual(lease.generation,1)

    def test_03_preview_is_only_classification_never_business_action(self):
        self.setup_message()
        lease=self.claim()
        result=self.worker.preview_and_quarantine(lease=lease,now=NOW)
        self.assertEqual(result['event_kind'],'message')
        self.assertEqual(result['category'],'text')
        self.assertTrue(result['ciphertext_integrity_verified'])
        self.assertTrue(result['manual_review_required'])
        self.assertFalse(result['processed_business_event'])
        self.assertFalse(result['meta_post_ack_allowed'])
        self.assertFalse(result['patient_identity_verified'])
        self.assertFalse(result['appointment_confirmed'])
        self.assertEqual(result['outbound_messages_sent'],0)
        self.assertNotIn(PII_MARKER,json.dumps(result))
        self.assertNotIn('5511999999999',json.dumps(result))

    def test_04_already_previewed_case_is_not_reclaimed(self):
        self.setup_message()
        self.worker.preview_and_quarantine(lease=self.claim(),now=NOW)
        self.assertIsNone(self.claim(now=NOW+timedelta(seconds=1)))
        self.assertEqual(self.worker.summary(clinic_id='clinic-a')['requires_manual_review'],1)

    def test_05_worker_crash_quarantines_expired_lease_not_retry(self):
        self.setup_message()
        self.claim()
        self.assertIsNone(self.claim(now=NOW+timedelta(seconds=61)))
        summary=self.worker.summary(clinic_id='clinic-a')
        self.assertEqual(summary['requires_manual_review'],1)
        self.assertEqual(summary['leased'],0)
        self.assertEqual(summary['not_claimed'],0)

    def test_06_old_claim_fenced_after_expiry(self):
        self.setup_message()
        lease=self.claim()
        with self.assertRaises(PermissionError):
            self.worker.preview_and_quarantine(
                lease=lease,now=NOW+timedelta(seconds=61))
        self.claim(now=NOW+timedelta(seconds=62))
        with self.assertRaises(PermissionError):
            self.worker.preview_and_quarantine(
                lease=lease,now=NOW+timedelta(seconds=63))

    def test_07_restart_does_not_reopen_reviewed_message(self):
        self.setup_message()
        self.worker.preview_and_quarantine(lease=self.claim(),now=NOW)
        self.inbox=self.reopen()
        self.worker=EncryptedMetaPreviewWorker(self.inbox)
        self.assertIsNone(self.claim())
        self.assertEqual(self.worker.summary(clinic_id='clinic-a')['requires_manual_review'],1)

    def test_08_restart_recovers_uncertain_lease_only_for_review(self):
        self.setup_message()
        lease=self.claim()
        self.inbox=self.reopen()
        self.worker=EncryptedMetaPreviewWorker(self.inbox)
        self.assertIsNone(self.claim(now=NOW+timedelta(seconds=61)))
        self.assertEqual(self.worker.summary(clinic_id='clinic-a')['requires_manual_review'],1)
        with self.assertRaises(PermissionError):
            self.worker.preview_and_quarantine(lease=lease,now=NOW+timedelta(seconds=62))

    def test_09_cross_clinic_claim_cannot_expose_event(self):
        self.setup_message()
        self.assertIsNone(self.claim('clinic-b'))
        lease=self.claim()
        forged=replace(lease,clinic_id='clinic-b')
        with self.assertRaises(PermissionError):
            self.worker.preview_and_quarantine(lease=forged,now=NOW)

    def test_10_unconfigured_clinic_denied_in_claim_and_summary(self):
        with self.assertRaises(PermissionError):
            self.claim('clinic-not-configured')
        with self.assertRaises(PermissionError):
            self.worker.summary(clinic_id='clinic-not-configured')

    def test_11_invalid_or_replayed_lease_token_denied(self):
        self.setup_message()
        lease=self.claim()
        with self.assertRaises(PermissionError):
            self.worker.preview_and_quarantine(
                lease=replace(lease,lease_secret='Z'*43),now=NOW)
        self.worker.preview_and_quarantine(lease=lease,now=NOW)
        with self.assertRaises(PermissionError):
            self.worker.preview_and_quarantine(lease=lease,now=NOW)

    def test_12_ciphertext_tamper_fails_integrity_and_quarantines(self):
        self.setup_message()
        lease=self.claim()
        with sqlite3.connect(self.path) as db:
            row=db.execute('''SELECT ciphertext FROM meta_encrypted_ingress''').fetchone()
            mutated=bytes([row[0][0]^1])+row[0][1:]
            db.execute('UPDATE meta_encrypted_ingress SET ciphertext=?',(mutated,))
        result=self.worker.preview_and_quarantine(lease=lease,now=NOW)
        self.assertFalse(result['ciphertext_integrity_verified'])
        self.assertEqual(result['category'],'unreadable')
        self.assertFalse(result['meta_post_ack_allowed'])
        self.assertEqual(self.worker.summary(clinic_id='clinic-a')['requires_manual_review'],1)

    def test_13_wrong_encryption_key_does_not_produce_plaintext(self):
        self.setup_message()
        self.inbox=self.reopen(keys={'clinic-a':b'Z'*32,'clinic-b':b'B'*32})
        self.worker=EncryptedMetaPreviewWorker(self.inbox)
        result=self.worker.preview_and_quarantine(lease=self.claim(),now=NOW)
        self.assertEqual(result['category'],'unreadable')
        self.assertFalse(result['ciphertext_integrity_verified'])

    def test_14_delivery_status_preview_is_read_only(self):
        self.save(batch(statuses=[mock_status()]))
        result=self.worker.preview_and_quarantine(lease=self.claim(),now=NOW)
        self.assertEqual(result['event_kind'],'status')
        self.assertEqual(result['category'],'delivered')
        self.assertFalse(result['appointment_confirmed'])

    def test_15_multiple_events_are_claimed_individually(self):
        self.save(batch(messages=[
            mock_message('wamid.fictional.a'),
            mock_message('wamid.fictional.b'),
            mock_message('wamid.fictional.c')]))
        seen=[]
        for _ in range(3):
            lease=self.claim()
            self.assertIsNotNone(lease)
            seen.append(lease.event_ref)
            self.worker.preview_and_quarantine(lease=lease,now=NOW)
        self.assertEqual(len(set(seen)),3)
        self.assertIsNone(self.claim())
        self.assertEqual(self.worker.summary(clinic_id='clinic-a')['requires_manual_review'],3)

    def test_16_concurrent_claims_are_mutually_exclusive(self):
        self.setup_message()
        with ThreadPoolExecutor(max_workers=5) as pool:
            claims=list(pool.map(lambda _:self.claim(),range(8)))
        self.assertEqual(sum(x is not None for x in claims),1)
        self.assertEqual(self.worker.summary(clinic_id='clinic-a')['leased'],1)

    def test_17_expired_retention_event_never_claimed_or_deleted(self):
        self.setup_message()
        at=NOW+timedelta(days=8)
        self.assertIsNone(self.claim(now=at))
        with self.assertRaisesRegex(RuntimeError,'supervised retention review'):
            self.inbox.expire(now=at)
        self.assertEqual(self.inbox.counts('clinic-a'),{'message':1})

    def test_18_reviewed_event_not_silently_deleted_at_retention(self):
        self.setup_message()
        self.worker.preview_and_quarantine(lease=self.claim(),now=NOW)
        with self.assertRaises(RuntimeError):
            self.inbox.expire(now=NOW+timedelta(days=9))
        self.assertEqual(self.worker.summary(clinic_id='clinic-a')['requires_manual_review'],1)

    def test_19_invalid_lease_type_denied(self):
        with self.assertRaises(TypeError):
            self.worker.preview_and_quarantine(lease=object(),now=NOW)

    def test_20_claim_rejects_invalid_bounds_and_naive_clock(self):
        self.setup_message()
        for duration in (0,1,9,301,True,'60'):
            with self.subTest(duration=duration),self.assertRaises(ValueError):
                self.worker.claim_next(clinic_id='clinic-a',now=NOW,
                                       lease_seconds=duration)
        with self.assertRaises(ValueError):
            self.claim(now=NOW.replace(tzinfo=None))

    def test_21_forged_generation_or_identity_denied(self):
        self.setup_message()
        lease=self.claim()
        for forged in (replace(lease,generation=2),
                       replace(lease,event_ref='a'*64),
                       replace(lease,lease_secret='bad')):
            with self.subTest(lease=repr(forged)),self.assertRaises(PermissionError):
                self.worker.preview_and_quarantine(lease=forged,now=NOW)
        self.assertEqual(self.worker.summary(clinic_id='clinic-a')['leased'],1)

    def test_22_no_external_transport_or_patient_content_api(self):
        self.setup_message()
        for prohibited in ('send','reply','post','get_plaintext',
                           'process_booking','acknowledge_meta_webhook'):
            self.assertFalse(hasattr(self.worker,prohibited))
        self.assertFalse(self.worker.summary(clinic_id='clinic-a')['provider_ack_allowed'])
        self.assertEqual(self.worker.summary(clinic_id='clinic-a')['business_actions_performed'],0)

    def test_23_two_clinics_do_not_share_work_rows(self):
        self.save(batch(messages=[mock_message()],phone=PHONES['clinic-a']))
        self.save(batch(messages=[mock_message()],phone=PHONES['clinic-b']))
        self.assertIsNotNone(self.claim('clinic-a'))
        self.assertEqual(self.worker.summary(clinic_id='clinic-a')['leased'],1)
        self.assertEqual(self.worker.summary(clinic_id='clinic-b')['leased'],0)
        self.assertIsNotNone(self.claim('clinic-b'))
        self.assertEqual(self.worker.summary(clinic_id='clinic-b')['leased'],1)

    def test_24_no_claim_does_not_create_duplicate_work_rows(self):
        self.setup_message()
        self.assertIsNotNone(self.claim())
        for _ in range(3):
            self.assertIsNone(self.claim())
        with sqlite3.connect(self.path) as db:
            count=db.execute('SELECT COUNT(*) FROM meta_encrypted_work').fetchone()[0]
        self.assertEqual(count,1)


if __name__=='__main__':
    unittest.main()
