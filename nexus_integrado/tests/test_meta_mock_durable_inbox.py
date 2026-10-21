"""Strict synthetic Meta inbox tests: safe replay, tenant isolation and rollback."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import hmac
import json
import sqlite3
import unittest

from nexus_adaptacao.meta_mock_durable_inbox import MockMetaDurableInbox

SECRET = b"synthetic-meta-app-secret-is-never-a-real-secret-123"
NOW = datetime(2026, 10, 21, 20, tzinfo=timezone.utc)
PHONE_A = "123456789012345"
PHONE_B = "987654321098765"
MID1 = "mock.inbound." + "a" * 32
MID2 = "mock.inbound." + "b" * 32


def fixture(*ids, phone=PHONE_A, **payload_overrides):
    value = {"messaging_product": "whatsapp",
             "metadata": {"phone_number_id": phone},
             "messages": [{"id": mid, "type": "mock_only"} for mid in ids]}
    value.update(payload_overrides)
    document = {"object": "whatsapp_business_account",
                "entry": [{"changes": [{"field": "messages", "value": value}]}]}
    return signed(document)


def signed(document):
    raw = json.dumps(document, separators=(",", ":"), sort_keys=True).encode()
    signature = "sha256=" + hmac.new(SECRET, raw, sha256).hexdigest()
    return raw, signature


class MetaMockDurableInboxTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "meta_synthetic.sqlite"
        self.kwargs = {
            "app_secret": SECRET,
            "clinic_phone_ids": {"clinic-A": PHONE_A, "clinic-B": PHONE_B},
        }
        self.inbox = MockMetaDurableInbox(self.path, **self.kwargs)

    def receive(self, batch=None):
        raw, signature = batch if batch is not None else fixture(MID1)
        return self.inbox.record_signed_mock_batch(
            raw=raw, signature=signature, now=NOW)

    def test_signed_mock_persists_without_real_ack(self):
        receipt = self.receive()
        self.assertEqual(receipt["clinic_id"], "clinic-A")
        self.assertEqual(receipt["recorded_mock_items"], 1)
        self.assertEqual(receipt["duplicate_mock_items"], 0)
        self.assertFalse(receipt["provider_real_ack_allowed"])
        self.assertFalse(receipt["patient_payload_stored"])
        self.assertEqual(receipt["messages_sent"], 0)
        self.assertEqual(receipt["provider_calls_made"], 0)
        self.assertEqual(receipt["bookings_created"], 0)
        self.assertEqual(self.inbox.mock_counts(clinic_id="clinic-A"), 1)

    def test_exact_replay_is_deduplicated_after_reopen(self):
        batch = fixture(MID1)
        self.receive(batch)
        self.inbox = MockMetaDurableInbox(self.path, **self.kwargs)
        output = self.receive(batch)
        self.assertEqual(output["recorded_mock_items"], 0)
        self.assertEqual(output["duplicate_mock_items"], 1)
        self.assertEqual(self.inbox.mock_counts(clinic_id="clinic-A"), 1)

    def test_regrouped_signed_retry_is_idempotent_per_item(self):
        first = self.receive(fixture(MID1))
        self.assertEqual(first["recorded_mock_items"], 1)
        later = self.receive(fixture(MID1, MID2))
        self.assertEqual(later["recorded_mock_items"], 1)
        self.assertEqual(later["duplicate_mock_items"], 1)
        self.assertEqual(self.inbox.mock_counts(clinic_id="clinic-A"), 2)
        another = self.receive(fixture(MID2))
        self.assertEqual(another["recorded_mock_items"], 0)
        self.assertEqual(another["duplicate_mock_items"], 1)

    def test_conflicting_persisted_item_digest_is_denied_atomically(self):
        self.receive(fixture(MID1))
        # Simulates collision/tampering with the receipt fingerprint in the DB.
        with sqlite3.connect(self.path) as db:
            db.execute("UPDATE meta_mock_inbox SET content_digest=?",
                       ("0"*64,))
        with self.assertRaises(ValueError):
            self.receive(fixture(MID1, MID2))
        self.assertEqual(self.inbox.mock_counts(clinic_id="clinic-A"), 1)

    def test_cross_clinic_isolation(self):
        self.receive(fixture(MID1, phone=PHONE_A))
        self.receive(fixture(MID1, phone=PHONE_B))
        self.assertEqual(self.inbox.mock_counts(clinic_id="clinic-A"), 1)
        self.assertEqual(self.inbox.mock_counts(clinic_id="clinic-B"), 1)

    def test_unknown_channel_denied(self):
        with self.assertRaises(PermissionError):
            self.receive(fixture(MID1, phone="111111111111111"))
        self.assertEqual(self.inbox.mock_counts(clinic_id="clinic-A"), 0)

    def test_tampered_or_unsigned_rejected_before_storage(self):
        raw, signature = fixture(MID1)
        for body, sig in [(raw+b"x", signature), (raw, ""), (raw, "sha256="+"0"*64)]:
            with self.subTest(body=body[-3:], sig=sig[:8]), self.assertRaises(PermissionError):
                self.receive((body, sig))
        self.assertEqual(self.inbox.mock_counts(clinic_id="clinic-A"), 0)

    def test_real_like_patient_message_is_never_accepted(self):
        real = {"messages": [{"id": MID1, "type": "text", "from": "5511999999999",
                             "text": {"body": "private patient health"}}]}
        with self.assertRaises(ValueError):
            self.receive(fixture(phone=PHONE_A, **real))
        self.assertFalse(self.path.read_bytes().find(b"private patient health") >= 0)
        self.assertEqual(self.inbox.mock_counts(clinic_id="clinic-A"), 0)

    def test_any_extra_contact_or_status_fails_closed(self):
        for override in ({"contacts": [{"name": "private"}]},
                         {"statuses": [{"status": "delivered"}]},
                         {"messages": [{"id": MID1, "type": "mock_only", "from": "fake"}]}):
            with self.subTest(override=override), self.assertRaises(ValueError):
                self.receive(fixture(MID1, **override))
        self.assertEqual(self.inbox.mock_counts(clinic_id="clinic-A"), 0)

    def test_duplicate_message_ids_within_batch_abort(self):
        with self.assertRaises(ValueError):
            self.receive(fixture(MID1, MID1))
        self.assertEqual(self.inbox.mock_counts(clinic_id="clinic-A"), 0)

    def test_all_or_nothing_invalid_item(self):
        with self.assertRaises(ValueError):
            self.receive(fixture(MID1, "real.id.1"))
        self.assertEqual(self.inbox.mock_counts(clinic_id="clinic-A"), 0)

    def test_nested_duplicate_json_fields_rejected(self):
        raw = (b'{"object":"whatsapp_business_account","entry":['
               b'{"changes":[{"field":"messages","value":{'
               b'"messaging_product":"whatsapp","messaging_product":"whatsapp",'
               b'"metadata":{"phone_number_id":"'+PHONE_A.encode()+b'"},'
               b'"messages":[{"id":"'+MID1.encode()+b'","type":"mock_only"}]'
               b'}}]}]}')
        signature = "sha256=" + hmac.new(SECRET, raw, sha256).hexdigest()
        with self.assertRaises(ValueError):
            self.receive((raw, signature))
        self.assertEqual(self.inbox.mock_counts(clinic_id="clinic-A"), 0)

    def test_parallel_same_batch_only_one_insert(self):
        batch = fixture(MID1)
        with ThreadPoolExecutor(max_workers=5) as pool:
            receipts = list(pool.map(lambda _: self.receive(batch), range(5)))
        self.assertEqual(sum(x["recorded_mock_items"] for x in receipts), 1)
        self.assertEqual(sum(x["duplicate_mock_items"] for x in receipts), 4)
        self.assertEqual(self.inbox.mock_counts(clinic_id="clinic-A"), 1)

    def test_signed_batch_two_mock_items(self):
        output = self.receive(fixture(MID1, MID2))
        self.assertEqual(output["recorded_mock_items"], 2)
        self.assertEqual(self.inbox.mock_counts(clinic_id="clinic-A"), 2)

    def test_db_contains_only_hashes_and_no_raw_payload(self):
        self.receive(fixture(MID1))
        data = self.path.read_bytes()
        self.assertNotIn(MID1.encode(), data)
        self.assertNotIn(b"messages", data)
        self.assertNotIn(b"body", data)
        with sqlite3.connect(self.path) as db:
            rows = db.execute("SELECT * FROM meta_mock_inbox").fetchall()
        self.assertEqual(len(rows), 1)
        self.assertEqual(len(rows[0][1]), 64)
        self.assertEqual(len(rows[0][2]), 64)

    def test_invalid_operator_configuration_is_denied(self):
        with self.assertRaises(ValueError):
            MockMetaDurableInbox(self.path, app_secret=b"short",
                                 clinic_phone_ids={"clinic-A": PHONE_A})
        with self.assertRaises(ValueError):
            MockMetaDurableInbox(self.path, app_secret=SECRET,
                                 clinic_phone_ids={"a": PHONE_A, "b": PHONE_A})

    def test_invalid_clock_fails_closed(self):
        raw, sig = fixture(MID1)
        with self.assertRaises(ValueError):
            self.inbox.record_signed_mock_batch(
                raw=raw, signature=sig, now=datetime(2026, 10, 21))
        self.assertEqual(self.inbox.mock_counts(clinic_id="clinic-A"), 0)


if __name__ == "__main__":
    unittest.main()
