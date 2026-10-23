"""Independent scope regressions on the unchanged e6d1b299 composition.

Real disposable PostgreSQL; Calendar, Meta HTTP, contacts and signatures are
synthetic. This does not configure or contact a provider. Original VM gates
and the restricted role remain active. Only these ten methods are selected.
"""
from io import BytesIO
import hashlib
import hmac
import json
import sys
import unittest
from unittest.mock import patch

from scripts.morpheus_change_confirmation_pg_suite import (
    ConfirmationPGTests, Connection, KEY, SECRET, PHONE, RECIPIENT, application,
)
from scripts.morpheus_booking_changes_pg_suite import OPT_IN

CASE_COUNT = 10


class ReceiptScopePGTests(ConfirmationPGTests):
    def accepted(self):
        self.assertTrue(self.outcome().may_notify)
        self.assertTrue(self.dispatch()['meta_accepted'])
        self.assertFalse(self.snapshot()['delivery_confirmed'])

    def enroll(self, clinic='clinic-a', recipient=RECIPIENT, key=KEY):
        digest = hmac.new(key, ('family_contact\0'+clinic+'\0'+recipient).encode(),
                          hashlib.sha256).hexdigest()
        with self.connect() as db:
            db.execute('INSERT INTO nexus_family_pilot_contacts VALUES (%s,%s,TRUE,%s) '
                       'ON CONFLICT DO NOTHING', (clinic, digest, 'PAI'))

    def change(self, *, phone=PHONE, recipient=RECIPIENT, provider=None, state='delivered'):
        return {'field': 'messages', 'value': {'messaging_product': 'whatsapp',
                'metadata': {'phone_number_id': phone}, 'statuses': [{
                    'id': provider or self.provider_id(), 'recipient_id': recipient,
                    'status': state}]}}

    def submit(self, changes=None, *, expected='200 OK', settings=None,
               forbid_database=False, tamper=False):
        raw = json.dumps({'object': 'whatsapp_business_account', 'entry': [
            {'changes': changes or [self.change()]}]}).encode()
        signature = 'sha256='+hmac.new(SECRET, raw, hashlib.sha256).hexdigest()
        if tamper:
            raw += b' '  # Valid JSON, different exact bytes from the signed body.
        request = {'REQUEST_METHOD': 'POST', 'PATH_INFO': '/webhooks/whatsapp',
                   'QUERY_STRING': '', 'CONTENT_TYPE': 'application/json',
                   'CONTENT_LENGTH': str(len(raw)), 'wsgi.input': BytesIO(raw),
                   'HTTP_X_HUB_SIGNATURE_256': signature}
        response = {}
        env = self.env(); env.update(settings or {})
        # Clear ambient configuration while preserving the original fixture
        # opt-in. The PG connection guard must remain active inside WSGI too.
        env['NEXUS_MORPHEUS_CHANGES_TESTS'] = OPT_IN
        with patch.dict('os.environ', env, clear=True):
            if forbid_database:
                with patch.object(sys.modules['psycopg'], 'connect',
                                  side_effect=AssertionError('Database forbidden')) as connect:
                    b''.join(application(request, lambda s,h: response.update(status=s)))
                    connect.assert_not_called()
            else:
                b''.join(application(request, lambda s,h: response.update(status=s)))
        self.assertEqual(response['status'], expected)
        self.assertEqual(self.meta_attempts, self.expected_attempts)

    def receipt_count(self):
        with self.connect() as db:
            return db.execute('SELECT count(*) FROM nexus_family_reply_receipts').fetchone()[0]

    def test_scope_01_other_enrolled_recipient_does_not_confirm(self):
        self.accepted(); self.expected_attempts=1
        other='5511000000002'; self.enroll(recipient=other)
        self.submit([self.change(recipient=other)])
        self.assertEqual(self.receipt_count(),1)
        self.assertFalse(self.snapshot()['delivery_confirmed'])
        self.submit(); self.assertTrue(self.snapshot()['delivery_confirmed'])

    def test_scope_02_unrelated_provider_id_stays_uncorrelated(self):
        self.accepted(); self.expected_attempts=1
        self.submit([self.change(provider='wamid.UNRELATED_SYNTHETIC')])
        self.assertEqual(self.receipt_count(),1)
        self.assertFalse(self.snapshot()['delivery_confirmed'])
        self.submit(); self.assertTrue(self.snapshot()['delivery_confirmed'])

    def test_scope_03_valid_other_clinic_route_cannot_confirm_original(self):
        self.accepted(); self.expected_attempts=1; self.enroll(clinic='clinic-b')
        self.submit(settings={'NEXUS_META_CLINIC_PHONE_IDS_JSON':json.dumps({'clinic-b':PHONE})})
        with self.connect() as db:
            self.assertEqual(db.execute('SELECT clinic_id FROM nexus_family_reply_receipts').fetchall(),
                             [('clinic-b',)])
        self.assertFalse(self.snapshot()['delivery_confirmed'])
        self.submit(); self.assertTrue(self.snapshot()['delivery_confirmed'])

    def test_scope_04_unknown_phone_denied_before_database(self):
        self.accepted(); self.expected_attempts=1
        self.submit([self.change(phone='1999999999999999')], expected='403 Forbidden',
                    forbid_database=True)
        self.assertEqual(self.receipt_count(),0)
        self.assertFalse(self.snapshot()['delivery_confirmed'])

    def test_scope_05_cross_clinic_batch_denied_atomically(self):
        self.accepted(); self.expected_attempts=1; other='1999999999999999'
        self.submit([self.change(),self.change(phone=other)], expected='403 Forbidden',
                    settings={'NEXUS_META_CLINIC_PHONE_IDS_JSON':json.dumps(
                        {'clinic-a':PHONE,'clinic-b':other})}, forbid_database=True)
        self.assertEqual(self.receipt_count(),0)
        self.assertFalse(self.snapshot()['delivery_confirmed'])

    def test_scope_06_old_revision_receipt_does_not_confirm_cancellation(self):
        self.accepted(); old_event=self.active_event; old_provider=self.provider_id()
        cancel=self.cancellation(); self.assertTrue(self.outcome(cancel).may_notify)
        self.assertTrue(self.dispatch(cancel)['meta_accepted']); self.expected_attempts=2
        self.submit([self.change(provider=old_provider)])
        self.assertFalse(self.snapshot()['delivery_confirmed'])
        latest=self.active_event; self.active_event=old_event
        self.assertTrue(self.snapshot()['delivery_confirmed'])
        self.active_event=latest; self.submit()
        self.assertTrue(self.snapshot()['delivery_confirmed'])

    def test_scope_07_reordered_statuses_preserve_delivery_without_resend(self):
        self.accepted(); self.expected_attempts=1
        for state in ('read','failed','sent','delivered','failed','read'):
            self.submit([self.change(state=state)])
        result=self.snapshot()
        self.assertTrue(result['delivery_confirmed']); self.assertTrue(result['failure_observed'])
        self.assertEqual(result['observed_states'],['sent','delivered','read','failed'])
        self.assertFalse(result['retry_allowed']); self.assertEqual(self.receipt_count(),4)
        self.assertIsNone(self.dispatch()); self.assertEqual(self.meta_attempts,1)

    def test_scope_08_changed_digest_key_does_not_rebind_old_reply(self):
        self.accepted(); self.expected_attempts=1
        other=b'fictional-replacement-digest-key-123456789'; self.enroll(key=other)
        self.submit(settings={'NEXUS_META_EVENT_DIGEST_KEY':other.decode()})
        self.assertEqual(self.receipt_count(),1)
        self.assertFalse(self.snapshot()['delivery_confirmed'])
        self.submit(); self.assertTrue(self.snapshot()['delivery_confirmed'])

    def test_scope_09_receipt_commit_rollback_requires_replay(self):
        self.accepted(); self.expected_attempts=1; self.commit_fault=('receipt','before')
        # Receipt ingestion later inserts a legacy event in the same transaction.
        # Keep this fault armed after that insert instead of losing its phase.
        observe=Connection.observe; reached=[]
        def latch_receipt(db, sql):
            observe(db,sql)
            if 'INSERT INTO nexus_family_reply_receipts' in sql:
                db.scope_receipt_seen=True; reached.append(True)
            if getattr(db,'scope_receipt_seen',False): db.phase='receipt'
        with patch.object(Connection,'observe',latch_receipt):
            self.submit(expected='503 Service Unavailable')
        self.commit_fault=None
        self.assertEqual(reached,[True], 'Fault must follow the actual receipt INSERT')
        self.assertEqual(self.receipt_count(),0)
        self.assertFalse(self.snapshot()['delivery_confirmed'])
        self.submit(); self.assertTrue(self.snapshot()['delivery_confirmed'])
        self.submit(); self.assertEqual(self.receipt_count(),1)

    def test_scope_10_exact_signed_body_tampering_denied_before_database(self):
        self.accepted(); self.expected_attempts=1
        self.submit(tamper=True, expected='403 Forbidden', forbid_database=True)
        self.assertEqual(self.receipt_count(),0)
        self.assertFalse(self.snapshot()['delivery_confirmed'])


def scope_suite():
    loader=unittest.TestLoader(); loader.testMethodPrefix='test_scope_'
    suite=loader.loadTestsFromTestCase(ReceiptScopePGTests)
    assert suite.countTestCases()==CASE_COUNT
    return suite
