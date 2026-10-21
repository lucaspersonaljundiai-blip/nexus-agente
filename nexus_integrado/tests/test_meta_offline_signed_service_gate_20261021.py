"""Offline signed WhatsApp service identity assertions — no real identities."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from hashlib import sha256
import hmac
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest

from nexus_adaptacao.meta_encrypted_preproduction_inbox import WhatsAppEncryptedIngress
from nexus_adaptacao.meta_encrypted_preview_worker import EncryptedMetaPreviewWorker
from nexus_adaptacao.meta_offline_worker_authorization import (
    AuthorizedOfflineMetaPreview, OfflineMetaWorkerPermitAuthority)
from nexus_adaptacao.meta_offline_signed_service_gate import OfflineSignedMetaServiceGate
from test_meta_encrypted_preproduction_inbox_20261021 import (
    NOW,SECRET,INDEX,KEYS,PHONES,batch,mock_message,signed)
from test_meta_offline_worker_authorization_20261021 import WORKERS,PERMIT_KEY

SERVICE_KEYS={
    'clinic-a':{'worker-alpha':b'1'*32,'worker-bravo':b'2'*32},
    'clinic-b':{'worker-charlie':b'3'*32}
}

class SignedOfflineServiceGateTests(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)/'meta.sqlite'
        self.inbox=WhatsAppEncryptedIngress(self.path,app_secret=SECRET,
            index_key=INDEX,data_keys=KEYS,clinic_phone_ids=PHONES)
        self.worker=EncryptedMetaPreviewWorker(self.inbox)
        self.authority=OfflineMetaWorkerPermitAuthority(self.inbox,
            permit_key=PERMIT_KEY,allowlisted_workers=WORKERS)
        self.gate=OfflineSignedMetaServiceGate(self.authority,
                                               service_keys=SERVICE_KEYS)
        self.facade=AuthorizedOfflineMetaPreview(self.worker,self.authority)

    def assertion(self, *,clinic='clinic-a',worker='worker-alpha',
                  action='claim_preview',ref=None,nonce='1'*32,
                  issued=NOW,expiry=None, key=None, **fields):
        claim={'clinic_id':clinic,'worker_id':worker,'action':action,
               'event_ref':ref,'nonce':nonce,'issued_at':issued.isoformat(),
               'expires_at':(expiry or NOW+timedelta(seconds=60)).isoformat()}
        claim.update(fields)
        raw=json.dumps(claim,separators=(',',':')).encode()
        if key is None:
            key=SERVICE_KEYS.get(clinic,{}).get(worker,b'f'*32)
        sig='sha256='+hmac.new(key,raw,sha256).hexdigest()
        return raw,sig

    def issue(self,**kwargs):
        raw,sig=self.assertion(**kwargs)
        return self.gate.authorize_and_issue(raw,sig,now=NOW)

    def store(self):
        raw,sig=signed(batch(messages=[mock_message()]))
        self.inbox.persist_signed(raw,sig,now=NOW)

    def test_01_valid_identity_grants_one_claim(self):
        self.store()
        grant=self.issue()
        lease=self.facade.claim(permit=grant,now=NOW)
        self.assertIsNotNone(lease)
        self.assertEqual(self.gate.counts(clinic_id='clinic-a')['consumed_signed_assertions'],1)

    def test_02_same_assertion_replay_denied(self):
        raw,sig=self.assertion()
        self.gate.authorize_and_issue(raw,sig,now=NOW)
        with self.assertRaises(PermissionError):
            self.gate.authorize_and_issue(raw,sig,now=NOW)
        self.assertEqual(self.authority.counts(clinic_id='clinic-a')['issued_local'],1)

    def test_03_signature_mismatch_denied_without_consumption(self):
        raw,sig=self.assertion()
        with self.assertRaises(PermissionError):
            self.gate.authorize_and_issue(raw.replace(b'worker-alpha',b'worker-bravo'),
                                          sig,now=NOW)
        self.assertEqual(self.gate.counts(clinic_id='clinic-a')['consumed_signed_assertions'],0)

    def test_04_wrong_key_denied(self):
        raw,sig=self.assertion(key=b'Z'*32)
        with self.assertRaises(PermissionError):
            self.gate.authorize_and_issue(raw,sig,now=NOW)

    def test_05_other_clinic_worker_denied(self):
        raw,sig=self.assertion(clinic='clinic-a',worker='worker-charlie')
        with self.assertRaises(PermissionError):
            self.gate.authorize_and_issue(raw,sig,now=NOW)

    def test_06_provisioned_second_clinic_works_without_touching_first(self):
        grant=self.issue(clinic='clinic-b',worker='worker-charlie')
        self.assertEqual(grant.clinic_id,'clinic-b')
        self.assertEqual(self.gate.counts(clinic_id='clinic-a')['consumed_signed_assertions'],0)

    def test_07_duplicate_json_keys_denied_even_if_signed(self):
        raw=(b'{"clinic_id":"clinic-a","clinic_id":"clinic-b"}')
        sig='sha256='+hmac.new(b'1'*32,raw,sha256).hexdigest()
        with self.assertRaises(ValueError):
            self.gate.authorize_and_issue(raw,sig,now=NOW)

    def test_08_extra_claim_fields_denied(self):
        raw,sig=self.assertion(patient_id='patient-secret')
        with self.assertRaises(ValueError):
            self.gate.authorize_and_issue(raw,sig,now=NOW)

    def test_09_expired_identity_claim_denied(self):
        raw,sig=self.assertion(expiry=NOW-timedelta(seconds=1))
        with self.assertRaises(PermissionError):
            self.gate.authorize_and_issue(raw,sig,now=NOW)

    def test_10_future_identity_claim_denied(self):
        raw,sig=self.assertion(issued=NOW+timedelta(seconds=30),
                               expiry=NOW+timedelta(seconds=80))
        with self.assertRaises(PermissionError):
            self.gate.authorize_and_issue(raw,sig,now=NOW)

    def test_11_stale_signed_claim_denied(self):
        raw,sig=self.assertion(issued=NOW-timedelta(minutes=2))
        with self.assertRaises(PermissionError):
            self.gate.authorize_and_issue(raw,sig,now=NOW)

    def test_12_invalid_nonce_denied(self):
        for nonce in ('not-a-nonce','G'*32,'0'*33,''):
            with self.subTest(nonce=nonce),self.assertRaises(ValueError):
                self.issue(nonce=nonce)

    def test_13_scope_must_bind_exact_event_ref(self):
        with self.assertRaises(ValueError):
            self.issue(action='inspect_preview',ref=None)
        with self.assertRaises(ValueError):
            self.issue(action='claim_preview',ref='a'*64)
        with self.assertRaises(ValueError):
            self.issue(action='send_message')
        grant=self.issue(action='inspect_preview',ref='a'*64)
        self.assertEqual(grant.event_ref,'a'*64)

    def test_14_signed_inspection_fences_different_event(self):
        self.store()
        claim=self.issue()
        lease=self.facade.claim(permit=claim,now=NOW)
        with self.assertRaises(PermissionError):
            self.facade.inspect(permit=self.issue(action='inspect_preview',
                  ref='a'*64,nonce='2'*32),lease=lease,now=NOW)
        permit=self.issue(action='inspect_preview',
                          ref=lease.event_ref,nonce='3'*32)
        outcome=self.facade.inspect(permit=permit,lease=lease,now=NOW)
        self.assertTrue(outcome['manual_review_required'])
        self.assertFalse(outcome['appointment_confirmed'])

    def test_15_concurrent_same_signed_claim_yields_one_permit(self):
        raw,sig=self.assertion()
        def work(_):
            try: return self.gate.authorize_and_issue(raw,sig,now=NOW)
            except PermissionError: return None
        with ThreadPoolExecutor(max_workers=6) as pool:
            outcomes=list(pool.map(work,range(12)))
        self.assertEqual(sum(x is not None for x in outcomes),1)
        self.assertEqual(self.authority.counts(clinic_id='clinic-a')['issued_local'],1)

    def test_16_consumed_assertion_stays_spent_after_restart(self):
        raw,sig=self.assertion()
        self.gate.authorize_and_issue(raw,sig,now=NOW)
        reopened=OfflineSignedMetaServiceGate(self.authority,
                                              service_keys=SERVICE_KEYS)
        with self.assertRaises(PermissionError):
            reopened.authorize_and_issue(raw,sig,now=NOW)

    def test_17_database_has_no_raw_credentials_or_worker_identity(self):
        self.issue()
        body=self.path.read_bytes()
        for secret in (b'worker-alpha',b'1'*32,b'1'*32,b'P'*32):
            self.assertNotIn(secret,body)

    def test_18_reject_key_reuse_or_missing_workers(self):
        variations=(
            {'clinic-a':{'worker-alpha':PERMIT_KEY,'worker-bravo':b'2'*32},
             'clinic-b':{'worker-charlie':b'3'*32}},
            {'clinic-a':{'worker-alpha':b'1'*32},
             'clinic-b':{'worker-charlie':b'3'*32}},
            {'clinic-a':{'worker-alpha':b'1'*32,'worker-bravo':b'1'*32},
             'clinic-b':{'worker-charlie':b'3'*32}},
        )
        for x in variations:
            with self.subTest(x=x),self.assertRaises(ValueError):
                OfflineSignedMetaServiceGate(self.authority,service_keys=x)

    def test_19_tokens_alone_cannot_post_or_book(self):
        self.store()
        permit=self.issue()
        self.assertFalse(hasattr(self.gate,'send'))
        self.assertFalse(hasattr(self.gate,'post'))
        self.assertFalse(self.gate.counts(clinic_id='clinic-a')['automatic_whatsapp_sending_enabled'])
        self.assertFalse(self.facade.claim(permit=permit,now=NOW).generation>1)

    def test_20_invalid_json_and_signature_format_denied(self):
        for raw in (b'',b'{}',b'[]',b'null',b'{not JSON}',b'x'*4100):
            sig='sha256='+hmac.new(b'1'*32,raw,sha256).hexdigest()
            with self.subTest(raw=raw[:15]),self.assertRaises(ValueError):
                self.gate.authorize_and_issue(raw,sig,now=NOW)
        raw,sig=self.assertion()
        for bad in ('',None,'sha256='+'Z'*64,'sha1='+sig[7:]):
            with self.subTest(sig=bad),self.assertRaises(PermissionError):
                self.gate.authorize_and_issue(raw,bad,now=NOW)


if __name__=='__main__':
    unittest.main()
