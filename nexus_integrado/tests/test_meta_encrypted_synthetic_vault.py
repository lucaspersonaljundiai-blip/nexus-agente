"""AES-256-GCM synthetic encrypted inbox tests: NO patient texts or Meta calls."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import sqlite3
import unittest

from nexus_adaptacao.meta_encrypted_synthetic_vault import (
    EncryptedSyntheticInboxVault, FictionalClinicKeySet,
)

NOW = datetime(2026, 10, 21, 18, 0, tzinfo=timezone.utc)
INDEX_KEY = bytes(range(32))
A_V1 = bytes(range(32, 64))
A_V2 = bytes(range(64, 96))
B_V1 = bytes(range(96, 128))
REF = "mock.inbound." + "a"*32
REF2 = "mock.inbound." + "b"*32
LABEL1 = b"MOCK_ONLY:appointment_request"
LABEL2 = b"MOCK_ONLY:reschedule_request"


class EncryptedSyntheticInboxVaultTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "synthetic-crypto.sqlite"
        self.keys = {
            "clinic-a": FictionalClinicKeySet("v1", {"v1": A_V1}),
            "clinic-b": FictionalClinicKeySet("v1", {"v1": B_V1}),
        }
        self.vault = EncryptedSyntheticInboxVault(
            self.path, index_key=INDEX_KEY, keysets_by_clinic=self.keys)

    def put(self, *, clinic="clinic-a", ref=REF, label=LABEL1,
            now=NOW, lifetime=1):
        return self.vault.put_mock(clinic_id=clinic, reference=ref, label=label,
                                   now=now, lifetime_days=lifetime)

    def read(self, *, clinic="clinic-a", ref=REF, now=NOW):
        return self.vault.read_mock(clinic_id=clinic, reference=ref, now=now)

    def test_aes_gcm_encrypts_and_round_trips_known_fixture(self):
        result = self.put()
        self.assertTrue(result["stored"])
        self.assertTrue(result["encrypted"])
        self.assertEqual(result["provider_calls"], 0)
        self.assertEqual(self.read(), LABEL1)
        self.assertEqual(self.vault.count_mock(clinic_id="clinic-a"), 1)

    def test_database_does_not_store_plaintext_reference_or_keys(self):
        self.put()
        blob = self.path.read_bytes()
        for forbidden in (LABEL1, REF.encode(), INDEX_KEY, A_V1, B_V1,
                          b"patient_phone", b"access_token"):
            self.assertNotIn(forbidden, blob)
        with sqlite3.connect(self.path) as db:
            row = db.execute("""
                SELECT reference_digest,key_id,nonce,ciphertext FROM encrypted_synthetic_inbox
            """).fetchone()
        self.assertEqual(len(row[0]), 64)
        self.assertEqual(row[1], "v1")
        self.assertEqual(len(row[2]), 12)
        self.assertEqual(len(row[3]), len(LABEL1) + 16)

    def test_distinct_encryption_nonce_per_record(self):
        self.put()
        self.put(ref=REF2)
        with sqlite3.connect(self.path) as db:
            rows = db.execute(
                "SELECT nonce,ciphertext FROM encrypted_synthetic_inbox").fetchall()
        self.assertEqual(len(rows), 2)
        self.assertNotEqual(rows[0][0], rows[1][0])
        self.assertNotEqual(rows[0][1], rows[1][1])

    def test_duplicate_same_reference_is_idempotent(self):
        self.assertTrue(self.put()["stored"])
        duplicate = self.put()
        self.assertFalse(duplicate["stored"])
        self.assertTrue(duplicate["duplicate"])
        self.assertEqual(self.vault.count_mock(clinic_id="clinic-a"), 1)

    def test_duplicate_reference_with_changed_label_is_blocked(self):
        self.put()
        with self.assertRaises(ValueError):
            self.put(label=LABEL2)
        self.assertEqual(self.read(), LABEL1)

    def test_clinic_data_is_not_readable_by_other_clinic(self):
        self.put()
        with self.assertRaises(LookupError):
            self.read(clinic="clinic-b")
        self.put(clinic="clinic-b", label=LABEL2)
        self.assertEqual(self.read(clinic="clinic-b"), LABEL2)
        self.assertEqual(self.read(), LABEL1)

    def test_ciphertext_tamper_fails_authentication(self):
        self.put()
        with sqlite3.connect(self.path) as db:
            (old,) = db.execute(
                "SELECT ciphertext FROM encrypted_synthetic_inbox").fetchone()
            damaged = bytearray(old)
            damaged[-1] ^= 1
            db.execute("UPDATE encrypted_synthetic_inbox SET ciphertext=?",
                       (bytes(damaged),))
        with self.assertRaises(PermissionError):
            self.read()
        with self.assertRaises(PermissionError):
            self.put()
        self.assertEqual(self.vault.count_mock(clinic_id="clinic-a"), 1)

    def test_nonce_tamper_fails_authentication(self):
        self.put()
        with sqlite3.connect(self.path) as db:
            nonce = bytearray(db.execute(
                "SELECT nonce FROM encrypted_synthetic_inbox").fetchone()[0])
            nonce[0] ^= 1
            db.execute("UPDATE encrypted_synthetic_inbox SET nonce=?",
                       (bytes(nonce),))
        with self.assertRaises(PermissionError):
            self.read()

    def test_ciphertext_swap_across_clinics_fails_aad(self):
        self.put()
        self.put(clinic="clinic-b", label=LABEL2)
        with sqlite3.connect(self.path) as db:
            nonce, ciphertext = db.execute(
                "SELECT nonce,ciphertext FROM encrypted_synthetic_inbox "
                "WHERE clinic_id='clinic-a'").fetchone()
            db.execute(
                "UPDATE encrypted_synthetic_inbox SET nonce=?,ciphertext=? "
                "WHERE clinic_id='clinic-b'", (nonce, ciphertext))
        with self.assertRaises(PermissionError):
            self.read(clinic="clinic-b")

    def test_key_rotation_reopens_existing_record_and_new_record(self):
        self.put()
        rotated = {
            "clinic-a": FictionalClinicKeySet(
                "v2", {"v1": A_V1, "v2": A_V2}),
            "clinic-b": self.keys["clinic-b"],
        }
        vault = EncryptedSyntheticInboxVault(
            self.path,index_key=INDEX_KEY,keysets_by_clinic=rotated)
        self.assertEqual(vault.read_mock(
            clinic_id="clinic-a",reference=REF,now=NOW),LABEL1)
        vault.put_mock(
            clinic_id="clinic-a",reference=REF2,label=LABEL2,now=NOW)
        with sqlite3.connect(self.path) as db:
            ids = {x[0] for x in db.execute(
                "SELECT key_id FROM encrypted_synthetic_inbox")}
        self.assertEqual(ids, {"v1","v2"})
        self.assertEqual(vault.read_mock(
            clinic_id="clinic-a",reference=REF2,now=NOW),LABEL2)

    def test_missing_historical_key_fails_closed(self):
        self.put()
        rotated = {
            "clinic-a": FictionalClinicKeySet("v2", {"v2": A_V2}),
            "clinic-b": self.keys["clinic-b"],
        }
        vault=EncryptedSyntheticInboxVault(
            self.path,index_key=INDEX_KEY,keysets_by_clinic=rotated)
        with self.assertRaises(PermissionError):
            vault.read_mock(clinic_id="clinic-a",reference=REF,now=NOW)
        with self.assertRaises(PermissionError):
            vault.put_mock(clinic_id="clinic-a",reference=REF,
                           label=LABEL1,now=NOW)

    def test_key_configuration_cannot_be_mutated_after_creation(self):
        original={"v1":A_V1}
        configured=FictionalClinicKeySet("v1",original)
        original["v1"]=B_V1
        self.assertEqual(configured.keys["v1"],A_V1)
        with self.assertRaises(TypeError):
            configured.keys["v1"]=B_V1
        self.assertNotIn(str(A_V1),repr(configured))
        self.assertNotIn(str(B_V1),repr(self.vault))

    def test_expired_mock_is_not_readable_or_reissued(self):
        self.put(lifetime=1)
        with self.assertRaises(PermissionError):
            self.read(now=NOW+timedelta(days=1))
        duplicate=self.put(now=NOW+timedelta(days=2))
        self.assertFalse(duplicate["stored"])
        self.assertTrue(duplicate["expired"])
        with self.assertRaises(PermissionError):
            self.read(now=NOW+timedelta(days=2))

    def test_strictly_reject_all_unapproved_payloads(self):
        for value in (
            b"hello",b"MOCK_ONLY:private health data",
            "MOCK_ONLY:appointment_request",b"",None,
            b"MOCK_ONLY:appointment_request\x00extra"
        ):
            with self.subTest(value=str(value)[:20]), self.assertRaises(PermissionError):
                self.put(label=value)
        self.assertEqual(self.vault.count_mock(clinic_id="clinic-a"),0)

    def test_invalid_reference_and_clinic_denied(self):
        for clinic, ref in (
            ("clinic-a", "wamid.HBgLMTIzNDU="),
            ("clinic-a", "551199999999"),
            ("clinic-a", "mock.inbound." + "g"*32),
            ("clinic-a", "mock.inbound." + "a"*32 + "extra"),
            ("clinic-a\x00other", REF),
            ("clinic-a/../other", REF),
            ("CLINIC-A", REF),
            ("clinic-bad?x=1", REF),
        ):
            with self.subTest(clinic=clinic,ref=ref), self.assertRaises(ValueError):
                self.put(clinic=clinic,ref=ref)

    def test_missing_clinic_denies_even_with_correct_key(self):
        with self.assertRaises(PermissionError):
            self.put(clinic="clinic-c")
        with self.assertRaises(PermissionError):
            self.vault.count_mock(clinic_id="clinic-c")

    def test_no_explicit_encryption_key_is_denied(self):
        for key in (None,b"short",b"a"*16,"secret"):
            with self.subTest(key=key),self.assertRaises(ValueError):
                FictionalClinicKeySet("v1",{"v1":key})
        with self.assertRaises(ValueError):
            FictionalClinicKeySet("v1",{"v1":A_V1,"v2":A_V1})
        with self.assertRaises(ValueError):
            EncryptedSyntheticInboxVault(
                self.path,index_key=b"short",keysets_by_clinic=self.keys)
        with self.assertRaises(ValueError):
            EncryptedSyntheticInboxVault(
                self.path,index_key=INDEX_KEY,keysets_by_clinic={})

    def test_mock_expiry_and_clock_are_validated(self):
        for lifetime in (0,8,-1,True,"1",1.5):
            with self.subTest(lifetime=lifetime),self.assertRaises(ValueError):
                self.put(lifetime=lifetime)
        with self.assertRaises(ValueError):
            self.put(now=datetime(2026,10,21,18))
        with self.assertRaises(ValueError):
            self.read(now=datetime(2026,10,21,18))

    def test_same_mock_reference_concurrent_receipts_are_one_record(self):
        with ThreadPoolExecutor(max_workers=7) as pool:
            receipts=list(pool.map(lambda _:self.put(),range(7)))
        self.assertEqual(sum(x["stored"] for x in receipts),1)
        self.assertEqual(sum(x["duplicate"] for x in receipts),6)
        self.assertEqual(self.vault.count_mock(clinic_id="clinic-a"),1)

    def test_sqlite_insert_error_does_not_leave_partial_record(self):
        with sqlite3.connect(self.path) as db:
            db.execute("""
                CREATE TRIGGER deny_fixture_insert
                BEFORE INSERT ON encrypted_synthetic_inbox
                BEGIN SELECT RAISE(ABORT,'test injected failure'); END
            """)
        with self.assertRaises(sqlite3.IntegrityError):
            self.put()
        self.assertEqual(self.vault.count_mock(clinic_id="clinic-a"),0)

    def test_wrong_index_key_cannot_locate_record(self):
        self.put()
        other=EncryptedSyntheticInboxVault(
            self.path,index_key=b"Z"*32,keysets_by_clinic=self.keys)
        with self.assertRaises(LookupError):
            other.read_mock(clinic_id="clinic-a",reference=REF,now=NOW)
        self.assertEqual(self.read(),LABEL1)

    def test_expiry_purge_requires_trusted_operator_attestation(self):
        self.put()
        for flag in (False,None,1,"yes"):
            with self.subTest(flag=flag),self.assertRaises(PermissionError):
                self.vault.purge_expired_mock(
                    clinic_id="clinic-a",now=NOW+timedelta(days=2),
                    operator_authorized_upstream=flag)
        self.assertEqual(self.vault.count_mock(clinic_id="clinic-a"),1)

    def test_purge_removes_only_expired_items_of_requested_clinic(self):
        self.put()
        self.put(clinic="clinic-b",label=LABEL2)
        self.put(ref=REF2,now=NOW+timedelta(days=2))
        outcome=self.vault.purge_expired_mock(
            clinic_id="clinic-a",now=NOW+timedelta(days=2),
            operator_authorized_upstream=True)
        self.assertEqual(outcome["deleted_fictional_items"],1)
        self.assertTrue(outcome["backup_and_wal_erasure_not_guaranteed"])
        self.assertEqual(self.vault.count_mock(clinic_id="clinic-a"),1)
        self.assertEqual(self.vault.count_mock(clinic_id="clinic-b"),1)
        self.assertEqual(self.read(ref=REF2,now=NOW+timedelta(days=2)),LABEL1)
        with self.assertRaises(LookupError):
            self.read()

    def test_purge_is_idempotent_and_exact_expiry_is_deleted(self):
        self.put()
        outcome=self.vault.purge_expired_mock(
            clinic_id="clinic-a",now=NOW+timedelta(days=1),
            operator_authorized_upstream=True)
        self.assertEqual(outcome["deleted_fictional_items"],1)
        self.assertEqual(outcome["expired_fictional_items_remaining"],0)
        duplicate=self.vault.purge_expired_mock(
            clinic_id="clinic-a",now=NOW+timedelta(days=2),
            operator_authorized_upstream=True)
        self.assertEqual(duplicate["deleted_fictional_items"],0)

    def test_purge_bounded_batch_and_no_early_deletion(self):
        self.put()
        self.put(ref=REF2)
        first=self.vault.purge_expired_mock(
            clinic_id="clinic-a",now=NOW+timedelta(hours=1),
            max_items=1,operator_authorized_upstream=True)
        self.assertEqual(first["deleted_fictional_items"],0)
        second=self.vault.purge_expired_mock(
            clinic_id="clinic-a",now=NOW+timedelta(days=2),
            max_items=1,operator_authorized_upstream=True)
        self.assertEqual(second["deleted_fictional_items"],1)
        self.assertEqual(second["expired_fictional_items_remaining"],1)
        third=self.vault.purge_expired_mock(
            clinic_id="clinic-a",now=NOW+timedelta(days=2),
            max_items=1,operator_authorized_upstream=True)
        self.assertEqual(third["deleted_fictional_items"],1)
        self.assertEqual(third["expired_fictional_items_remaining"],0)

    def test_purge_rejects_invalid_batch_clinic_and_clock(self):
        self.put()
        base={"clinic_id":"clinic-a","now":NOW+timedelta(days=2),
              "max_items":1,"operator_authorized_upstream":True}
        for bad in (False,0,-1,501,None,1.1,"1"):
            with self.subTest(max_items=bad),self.assertRaises(ValueError):
                self.vault.purge_expired_mock(**{**base,"max_items":bad})
        for clinic in ("clinic-unknown","clinic-a;DROP TABLE"):
            with self.subTest(clinic=clinic),self.assertRaises(
                    (PermissionError,ValueError)):
                self.vault.purge_expired_mock(**{**base,"clinic_id":clinic})
        with self.assertRaises(ValueError):
            self.vault.purge_expired_mock(
                **{**base,"now":datetime(2026,10,22)})
        self.assertEqual(self.vault.count_mock(clinic_id="clinic-a"),1)

    def test_wrong_clinic_key_cannot_decrypt(self):
        self.put()
        wrong={"clinic-a":FictionalClinicKeySet("v1",{"v1":B_V1}),
               "clinic-b":self.keys["clinic-b"]}
        other=EncryptedSyntheticInboxVault(
            self.path,index_key=INDEX_KEY,keysets_by_clinic=wrong)
        with self.assertRaises(PermissionError):
            other.read_mock(clinic_id="clinic-a",reference=REF,now=NOW)


if __name__=="__main__":
    unittest.main()
