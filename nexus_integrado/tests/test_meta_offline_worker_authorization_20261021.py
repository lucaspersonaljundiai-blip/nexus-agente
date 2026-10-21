"""One-use clinic/operation worker grant regressions for fictional Meta events."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import sqlite3
import unittest

from nexus_adaptacao.meta_encrypted_preproduction_inbox import WhatsAppEncryptedIngress
from nexus_adaptacao.meta_encrypted_preview_worker import EncryptedMetaPreviewWorker
from nexus_adaptacao.meta_offline_worker_authorization import (
    OfflineMetaWorkerPermitAuthority, AuthorizedOfflineMetaPreview
)
from test_meta_encrypted_preproduction_inbox_20261021 import (
    NOW, SECRET, INDEX, KEYS, PHONES, PII_MARKER, batch, mock_message, signed
)

PERMIT_KEY=b'P'*32
WORKERS={'clinic-a':('worker-alpha','worker-bravo'),
         'clinic-b':('worker-charlie',)}


class OfflineMetaWorkerAuthTests(unittest.TestCase):
    def setUp(self):
        temp=TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.db=Path(temp.name)/'meta.sqlite'
        self.inbox=WhatsAppEncryptedIngress(
            self.db,app_secret=SECRET,index_key=INDEX,
            data_keys=KEYS,clinic_phone_ids=PHONES)
        self.worker=EncryptedMetaPreviewWorker(self.inbox)
        self.auth=self.authority()
        self.gate=AuthorizedOfflineMetaPreview(self.worker,self.auth)

    def authority(self, *, key=PERMIT_KEY, workers=WORKERS):
        return OfflineMetaWorkerPermitAuthority(
            self.inbox,permit_key=key,allowlisted_workers=workers)

    def store(self, clinic='clinic-a', event_id='wamid.fictional.message.1'):
        payload=batch(phone=PHONES[clinic],
                      messages=[mock_message(event_id)])
        raw,sig=signed(payload)
        return self.inbox.persist_signed(raw,sig,now=NOW)

    def permit(self, action='claim_preview', clinic='clinic-a',
               worker=None, ref=None, now=NOW, ttl=90):
        default={'clinic-a':'worker-alpha','clinic-b':'worker-charlie'}
        return self.auth.issue_test_permit(
            clinic_id=clinic,worker_id=worker or default[clinic],
            action=action,event_ref=ref,now=now,ttl_seconds=ttl)

    def claim(self, clinic='clinic-a', now=NOW):
        return self.gate.claim(
            permit=self.permit(clinic=clinic,now=now),now=now)

    def test_01_claim_requires_one_use_token_and_no_patient_data(self):
        self.store()
        permit=self.permit()
        lease=self.gate.claim(permit=permit,now=NOW)
        self.assertIsNotNone(lease)
        self.assertEqual(lease.clinic_id,'clinic-a')
        self.assertNotIn(permit.secret,repr(permit))
        self.assertNotIn(PII_MARKER,repr(permit))
        self.assertEqual(self.auth.counts(clinic_id='clinic-a')['consumed_local'],1)

    def test_02_absent_permit_does_not_consume_message(self):
        self.store()
        with self.assertRaises(PermissionError):
            self.gate.claim(permit=None,now=NOW)
        self.assertEqual(self.worker.summary(clinic_id='clinic-a')['not_claimed'],1)

    def test_03_same_token_cannot_claim_twice(self):
        self.store()
        permit=self.permit()
        self.assertIsNotNone(self.gate.claim(permit=permit,now=NOW))
        with self.assertRaises(PermissionError):
            self.gate.claim(permit=permit,now=NOW)
        self.assertEqual(self.worker.summary(clinic_id='clinic-a')['leased'],1)

    def test_04_inspect_requires_different_grant_bound_to_event(self):
        self.store()
        lease=self.claim()
        wrong_action=self.permit('claim_preview')
        with self.assertRaises(PermissionError):
            self.gate.inspect(permit=wrong_action,lease=lease,now=NOW)
        grant=self.permit('inspect_preview',ref=lease.event_ref)
        result=self.gate.inspect(permit=grant,lease=lease,now=NOW)
        self.assertEqual(result['category'],'text')
        self.assertFalse(result['meta_post_ack_allowed'])
        self.assertFalse(result['processed_business_event'])

    def test_05_inspect_token_is_one_use_even_for_success(self):
        self.store()
        lease=self.claim()
        grant=self.permit('inspect_preview',ref=lease.event_ref)
        self.gate.inspect(permit=grant,lease=lease,now=NOW)
        with self.assertRaises(PermissionError):
            self.gate.inspect(permit=grant,lease=lease,now=NOW)

    def test_06_token_for_other_event_cannot_read_first_event(self):
        self.store(event_id='wamid.fictional.one')
        self.store(event_id='wamid.fictional.two')
        first=self.claim()
        other_id=next(row[0] for row in sqlite3.connect(self.db).execute(
            "SELECT event_ref FROM meta_encrypted_ingress WHERE event_ref!=?",
            (first.event_ref,)).fetchall())
        grant=self.permit('inspect_preview',ref=other_id)
        with self.assertRaises(PermissionError):
            self.gate.inspect(permit=grant,lease=first,now=NOW)
        self.assertEqual(self.worker.summary(clinic_id='clinic-a')['leased'],1)

    def test_07_clinic_b_permit_does_not_claim_a_messages(self):
        self.store('clinic-a')
        b=self.permit(clinic='clinic-b')
        self.assertIsNone(self.gate.claim(permit=b,now=NOW))
        self.assertEqual(self.worker.summary(clinic_id='clinic-a')['not_claimed'],1)
        self.assertEqual(self.auth.counts(clinic_id='clinic-a')['consumed_local'],0)

    def test_08_cross_clinic_forgery_is_denied_without_spending_grant(self):
        self.store('clinic-a')
        valid=self.permit(clinic='clinic-a')
        forged=replace(valid,clinic_id='clinic-b')
        with self.assertRaises(PermissionError):
            self.gate.claim(permit=forged,now=NOW)
        self.assertIsNotNone(self.gate.claim(permit=valid,now=NOW))

    def test_09_unlisted_worker_cannot_issue_any_grants(self):
        with self.assertRaises(PermissionError):
            self.permit(worker='unknown-worker')
        self.assertEqual(self.auth.counts(clinic_id='clinic-a')['issued_local'],0)

    def test_10_wrong_clinic_worker_denied(self):
        with self.assertRaises(PermissionError):
            self.permit(worker='worker-charlie',clinic='clinic-a')

    def test_11_expired_worker_token_is_never_accepted(self):
        self.store()
        grant=self.permit(ttl=10)
        with self.assertRaises(PermissionError):
            self.gate.claim(permit=grant,now=NOW+timedelta(seconds=10))
        self.assertEqual(self.worker.summary(clinic_id='clinic-a')['not_claimed'],1)

    def test_12_malformed_worker_issuance_denied(self):
        examples=(
            {'action':'delete_records'},
            {'action':'inspect_preview'},
            {'action':'claim_preview','ref':'a'*64},
            {'action':'inspect_preview','ref':'not-an-event'},
            {'action':'inspect_preview','ref':'G'*64},
            {'ttl':0},
            {'ttl':301},
            {'ttl':True},
            {'clinic':'clinic-c','worker':'worker-alpha'},
        )
        for example in examples:
            with self.subTest(example=example), self.assertRaises((ValueError,PermissionError)):
                self.permit(**example)

    def test_13_fake_secret_denied(self):
        self.store()
        valid=self.permit()
        forged=replace(valid,secret='Z'*43)
        with self.assertRaises(PermissionError):
            self.gate.claim(permit=forged,now=NOW)
        self.assertIsNotNone(self.gate.claim(permit=valid,now=NOW))

    def test_14_expiry_does_not_delete_or_free_business_message(self):
        self.store()
        permit=self.permit(ttl=10)
        with self.assertRaises(PermissionError):
            self.gate.claim(permit=permit,now=NOW+timedelta(minutes=1))
        self.assertEqual(self.inbox.counts('clinic-a'),{'message':1})
        self.assertFalse(self.auth.counts(clinic_id='clinic-a')['live_provider_permissions_granted'])

    def test_15_restarted_authority_remembers_consumed_permit(self):
        self.store()
        grant=self.permit()
        self.gate.claim(permit=grant,now=NOW)
        auth2=self.authority()
        gate2=AuthorizedOfflineMetaPreview(self.worker,auth2)
        with self.assertRaises(PermissionError):
            gate2.claim(permit=grant,now=NOW)

    def test_16_concurrent_consumers_only_one_can_use_grant(self):
        self.store()
        grant=self.permit()
        def attempt(_):
            try:
                return self.gate.claim(permit=grant,now=NOW)
            except PermissionError:
                return None
        with ThreadPoolExecutor(max_workers=6) as pool:
            results=list(pool.map(attempt,range(10)))
        self.assertEqual(sum(lease is not None for lease in results),1)
        self.assertEqual(self.worker.summary(clinic_id='clinic-a')['leased'],1)

    def test_17_new_grant_does_not_double_claim_one_lease(self):
        self.store()
        self.claim()
        self.assertIsNone(self.claim())
        self.assertEqual(self.worker.summary(clinic_id='clinic-a')['leased'],1)

    def test_18_invalid_cryptographic_config_and_identity_list_denied(self):
        for key,workers in (
            (b'short',WORKERS),
            (INDEX,WORKERS),
            (KEYS['clinic-a'],WORKERS),
            (PERMIT_KEY,{'clinic-a':('A Bad Worker',)}),
            (PERMIT_KEY,{'clinic-a':('worker-alpha','worker-alpha')}),
            (PERMIT_KEY,{'unknown-clinic':('worker-alpha',)}),
        ):
            with self.subTest(key=key,workers=workers),self.assertRaises(ValueError):
                self.authority(key=key,workers=workers)

    def test_19_inspection_cannot_use_scoped_permit_on_fake_lease(self):
        self.store()
        lease=self.claim()
        grant=self.permit('inspect_preview',ref=lease.event_ref)
        forged=replace(lease,lease_secret='invalid-lease-token-not-real')
        with self.assertRaises(PermissionError):
            self.gate.inspect(permit=grant,lease=forged,now=NOW)
        self.assertEqual(self.worker.summary(clinic_id='clinic-a')['leased'],1)

    def test_20_operator_credential_never_written_in_plaintext(self):
        grant=self.permit(worker='worker-bravo')
        dbbytes=self.db.read_bytes()
        self.assertNotIn(b'worker-bravo',dbbytes)
        self.assertNotIn(grant.secret.encode(),dbbytes)
        self.assertNotIn(b'P'*32,dbbytes)

    def test_21_scope_change_does_not_retarget_spent_or_new_grant(self):
        self.store()
        original=self.permit()
        fake=replace(original,action='inspect_preview',event_ref='a'*64)
        with self.assertRaises(PermissionError):
            self.gate.claim(permit=fake,now=NOW)
        self.assertIsNotNone(self.gate.claim(permit=original,now=NOW))

    def test_22_permissions_do_not_create_real_outbound_or_ack(self):
        self.store()
        lease=self.claim()
        output=self.gate.inspect(
            permit=self.permit('inspect_preview',ref=lease.event_ref),
            lease=lease,now=NOW)
        self.assertFalse(output['appointment_confirmed'])
        self.assertEqual(output['outbound_messages_sent'],0)
        self.assertFalse(output['meta_post_ack_allowed'])
        self.assertFalse(self.auth.counts(clinic_id='clinic-a')['live_provider_permissions_granted'])

    def test_23_clinic_b_cannot_access_clinic_a_permit_registry(self):
        self.permit(clinic='clinic-a')
        self.assertEqual(self.auth.counts(clinic_id='clinic-b')['issued_local'],0)
        with self.assertRaises(PermissionError):
            self.auth.counts(clinic_id='fake')

    def test_24_naive_issuance_and_consumption_clocks_denied(self):
        with self.assertRaises(ValueError):
            self.permit(now=NOW.replace(tzinfo=None))
        grant=self.permit()
        with self.assertRaises(ValueError):
            self.gate.claim(permit=grant,now=NOW.replace(tzinfo=None))
        self.assertEqual(self.auth.counts(clinic_id='clinic-a')['consumed_local'],0)


if __name__=='__main__':
    unittest.main()
