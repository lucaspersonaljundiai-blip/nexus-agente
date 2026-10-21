"""Offline signed service reply receipts and billing isolation."""
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from datetime import datetime,timedelta,timezone
from concurrent.futures import ThreadPoolExecutor
from zoneinfo import ZoneInfo

from nexus_adaptacao.billing import BillingLedger
from nexus_adaptacao.billing_gateway import SimulatedServiceDelivery

NOW=datetime(2026,10,20,12,0,tzinfo=timezone.utc)

class DeliveryBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)/'receipt.sqlite'
        self.ledger=BillingLedger(self.path,hmac_key=b'b'*32)
        self.gate=SimulatedServiceDelivery(self.path,'clinic1',phone_number_id='112233445566',
                                           app_secret=b'a'*32,ledger=self.ledger)

    def send(self,msg='mock.1',patient='patient1',kind='patient_service_reply',consent=True):
        return self.gate.register_mock_reply(message_id=msg,patient_external_id=patient,
                                               kind=kind,consent=consent)

    def receipt(self,msg='mock.1',status='delivered',at=NOW,gate=None,now=None):
        gate=gate or self.gate
        raw,sig=gate.signed_fixture(msg,status,at)
        return gate.receive_signed_fixture(raw,sig,now=now or at)

    def test_delivered_counts_one(self):
        self.send()
        self.assertTrue(self.receipt()['counted'])
        self.assertEqual(self.ledger.count('clinic1','2026-10'),1)
    def test_read_duplicate_not_counted(self):
        self.send();self.receipt()
        self.assertFalse(self.receipt(status='read',at=NOW+timedelta(minutes=3))['counted'])
    def test_delivered_replay_different_month_does_not_shift(self):
        first=datetime(2026,11,1,2,59,tzinfo=timezone.utc)
        self.send();self.receipt(at=first)
        second=first+timedelta(minutes=2)
        self.assertFalse(self.receipt(status='read',at=second)['counted'])
        self.assertEqual(self.ledger.count('clinic1','2026-10'),1)
        self.assertEqual(self.ledger.count('clinic1','2026-11'),0)
    def test_sent_and_failed_not_billable(self):
        self.send()
        self.assertFalse(self.receipt(status='sent')['counted'])
        self.assertFalse(self.receipt(status='failed')['counted'])
        self.assertEqual(self.ledger.count('clinic1','2026-10'),0)
    def test_offer_reminder_marketing_never_billable(self):
        for kind in ('offer','reminder','marketing'):
            msg='mock.'+kind
            self.send(msg=msg,kind=kind)
            self.assertFalse(self.receipt(msg=msg)['counted'])
        self.assertEqual(self.ledger.count('clinic1','2026-10'),0)
    def test_no_permission_no_registration(self):
        with self.assertRaises(PermissionError):self.send(consent=False)
        with self.assertRaises(PermissionError):self.receipt()
    def test_unknown_message_rejected(self):
        with self.assertRaises(PermissionError):self.receipt()
    def test_wrong_signature_rejected(self):
        self.send();raw,sig=self.gate.signed_fixture('mock.1','delivered',NOW)
        with self.assertRaises(PermissionError):self.gate.receive_signed_fixture(raw,sig[:-1]+'0',now=NOW)
    def test_unsigned_rejected(self):
        self.send();raw,sig=self.gate.signed_fixture('mock.1','delivered',NOW)
        with self.assertRaises(PermissionError):self.gate.receive_signed_fixture(raw,'',now=NOW)
    def test_wrong_phone_rejected(self):
        self.send();raw,sig=self.gate.signed_fixture('mock.1','delivered',NOW)
        altered=json.loads(raw);altered['phone_number_id']='99999999999'
        raw=json.dumps(altered).encode()
        import hmac,hashlib
        signature='sha256='+hmac.new(b'a'*32,raw,hashlib.sha256).hexdigest()
        with self.assertRaises(PermissionError):self.gate.receive_signed_fixture(raw,signature,now=NOW)
    def test_wrong_clinic_rejected(self):
        self.send()
        other=SimulatedServiceDelivery(self.path,'clinic2',phone_number_id='99999999999',
                                  app_secret=b'c'*32,ledger=self.ledger)
        with self.assertRaises(PermissionError):self.receipt(gate=other)
    def test_new_patient_same_month_once(self):
        self.send('m1');self.send('m2')
        self.assertTrue(self.receipt('m1')['counted'])
        self.assertFalse(self.receipt('m2')['counted'])
        self.assertEqual(self.ledger.count('clinic1','2026-10'),1)
    def test_other_patient_counts(self):
        self.send('m1');self.send('m2','patient2')
        self.receipt('m1');self.receipt('m2')
        self.assertEqual(self.ledger.count('clinic1','2026-10'),2)
    def test_immutable_binding(self):
        self.send()
        self.assertFalse(self.send()['registered'])
        with self.assertRaises(ValueError):self.send(patient='other')
        with self.assertRaises(ValueError):self.send(kind='marketing')
    def test_no_raw_patient_in_db(self):
        secret='patient-private-opaque-identifier'
        self.send(patient=secret)
        with sqlite3.connect(self.path) as db:
            dump=''.join(str(row) for row in db.execute('SELECT * FROM mock_service_outbound'))
        self.assertNotIn(secret,dump)
    def test_stale_callback_rejected(self):
        self.send();with_time=NOW+timedelta(days=4)
        with self.assertRaises(ValueError):self.receipt(now=with_time)
    def test_future_callback_rejected(self):
        self.send()
        with self.assertRaises(ValueError):self.receipt(at=NOW+timedelta(minutes=6),now=NOW)
    def test_bad_status_rejected(self):
        self.send()
        with self.assertRaises(ValueError):self.receipt(status='unknown')
    def test_bad_payload_rejected(self):
        self.send();raw,sig=self.gate.signed_fixture('mock.1','delivered',NOW)
        import hmac,hashlib
        tampered=json.loads(raw);tampered['extra']='value'
        raw=json.dumps(tampered).encode()
        sig='sha256='+hmac.new(b'a'*32,raw,hashlib.sha256).hexdigest()
        with self.assertRaises(ValueError):self.gate.receive_signed_fixture(raw,sig,now=NOW)
    def test_concurrent_two_callbacks_one_count(self):
        self.send()
        with ThreadPoolExecutor(max_workers=6) as pool:
            results=list(pool.map(lambda _:self.receipt(),range(12)))
        self.assertEqual(sum(int(r['counted']) for r in results),1)
    def test_reopen_after_restart(self):
        self.send();self.receipt()
        reopened=SimulatedServiceDelivery(self.path,'clinic1',phone_number_id='112233445566',
                        app_secret=b'a'*32,ledger=BillingLedger(self.path,hmac_key=b'b'*32))
        self.assertFalse(self.receipt(gate=reopened)['counted'])

if __name__=='__main__':unittest.main()