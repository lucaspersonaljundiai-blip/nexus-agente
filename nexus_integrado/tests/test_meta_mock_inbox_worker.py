"""Offline synthetic Meta inbox worker regression tests, zero provider calls."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import hmac
import json
import sqlite3
import unittest

from nexus_adaptacao.meta_mock_durable_inbox import MockMetaDurableInbox
from nexus_adaptacao.meta_mock_inbox_worker import (
    SyntheticMetaInboxWorker, SyntheticWorkLease,
)

SECRET = b"fictional-meta-worker-key-at-least-thirty-two-bytes"
PHONE_A, PHONE_B = "123456789012345", "987654321098765"
MID_A = "mock.inbound."+"a"*32
MID_B = "mock.inbound."+"b"*32
NOW = datetime(2026, 10, 21, 20, 0, tzinfo=timezone.utc)


def mock_batch(*ids, phone=PHONE_A):
    obj = {"object":"whatsapp_business_account","entry":[{"changes":[{
        "field":"messages","value":{"messaging_product":"whatsapp",
        "metadata":{"phone_number_id":phone},
        "messages":[{"id":x,"type":"mock_only"} for x in ids]}
    }]}]}
    raw=json.dumps(obj,sort_keys=True,separators=(",",":")).encode()
    sign="sha256="+hmac.new(SECRET,raw,sha256).hexdigest()
    return raw,sign


class SyntheticMetaInboxWorkerTests(unittest.TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)/"synthetic.sqlite"
        self.kwargs=dict(app_secret=SECRET,
                          clinic_phone_ids={"clinic-a":PHONE_A,
                                            "clinic-b":PHONE_B})
        self.inbox=MockMetaDurableInbox(self.path,**self.kwargs)
        self.worker=SyntheticMetaInboxWorker(self.inbox)

    def receive(self, *ids, phone=PHONE_A):
        raw, sig=mock_batch(*ids,phone=phone)
        return self.inbox.record_signed_mock_batch(
            raw=raw,signature=sig,now=NOW)

    def claim(self, *, clinic="clinic-a", now=NOW, seconds=60):
        return self.worker.claim_next(clinic_id=clinic,now=now,
                                      lease_seconds=seconds)

    def finish(self, lease, *, now=NOW):
        return self.worker.finish_mock(lease=lease,now=now)

    def test_empty_inbox_has_no_work(self):
        self.assertIsNone(self.claim())
        self.assertEqual(self.worker.counts(clinic_id="clinic-a")["received_synthetic"],0)

    def test_one_claim_then_complete_never_contacts_meta(self):
        self.receive(MID_A)
        lease=self.claim()
        self.assertIsInstance(lease,SyntheticWorkLease)
        self.assertIsNone(self.claim())
        result=self.finish(lease)
        self.assertTrue(result["synthetic_item_done"])
        self.assertFalse(result["meta_ack_allowed"])
        self.assertEqual(result["provider_calls_made"],0)
        self.assertEqual(result["bookings_created"],0)
        self.assertIsNone(self.claim())
        self.assertEqual(self.worker.counts(clinic_id="clinic-a")["done"],1)

    def test_two_distinct_messages_process_once_each(self):
        self.receive(MID_A,MID_B)
        a=self.claim()
        b=self.claim()
        self.assertNotEqual(a.item_digest,b.item_digest)
        self.assertIsNone(self.claim())
        self.finish(a)
        self.finish(b)
        self.assertEqual(self.worker.counts(clinic_id="clinic-a")["done"],2)

    def test_duplicate_inbound_never_creates_second_task(self):
        self.receive(MID_A)
        self.receive(MID_A)
        a=self.claim()
        self.finish(a)
        self.assertIsNone(self.claim())
        self.assertEqual(self.worker.counts(clinic_id="clinic-a")["done"],1)

    def test_two_clinics_isolated(self):
        self.receive(MID_A,phone=PHONE_A)
        self.receive(MID_A,phone=PHONE_B)
        first=self.claim(clinic="clinic-a")
        second=self.claim(clinic="clinic-b")
        self.assertNotEqual(first.item_digest,second.item_digest)
        self.finish(first)
        self.assertEqual(self.worker.counts(clinic_id="clinic-a")["done"],1)
        self.assertEqual(self.worker.counts(clinic_id="clinic-b")["done"],0)
        self.finish(second)
        self.assertEqual(self.worker.counts(clinic_id="clinic-b")["done"],1)

    def test_same_item_parallel_claim_has_exactly_one_winner(self):
        self.receive(MID_A)
        with ThreadPoolExecutor(max_workers=8) as pool:
            leases=list(pool.map(lambda _:self.claim(),range(8)))
        self.assertEqual(sum(x is not None for x in leases),1)
        self.finish(next(x for x in leases if x is not None))
        self.assertEqual(self.worker.counts(clinic_id="clinic-a")["done"],1)

    def test_parallel_completion_only_one_wins(self):
        self.receive(MID_A)
        lease=self.claim()
        def try_finish(_):
            try:
                return self.finish(lease)["synthetic_item_done"]
            except PermissionError:
                return False
        with ThreadPoolExecutor(max_workers=6) as pool:
            outcomes=list(pool.map(try_finish,range(6)))
        self.assertEqual(outcomes.count(True),1)
        self.assertEqual(outcomes.count(False),5)

    def test_expired_lease_reclaimed_with_incremented_fence(self):
        self.receive(MID_A)
        first=self.claim(seconds=10)
        second=self.claim(now=NOW+timedelta(seconds=10),seconds=60)
        self.assertEqual(second.generation,first.generation+1)
        self.assertNotEqual(first.secret,second.secret)
        with self.assertRaises(PermissionError):
            self.finish(first,now=NOW+timedelta(seconds=11))
        self.finish(second,now=NOW+timedelta(seconds=12))
        self.assertEqual(self.worker.counts(clinic_id="clinic-a")["done"],1)

    def test_work_survives_process_restart(self):
        self.receive(MID_A)
        old=self.claim(seconds=10)
        self.inbox=MockMetaDurableInbox(self.path,**self.kwargs)
        self.worker=SyntheticMetaInboxWorker(self.inbox)
        self.assertIsNone(self.claim())
        new=self.claim(now=NOW+timedelta(seconds=11))
        self.assertEqual(new.generation,old.generation+1)
        self.finish(new,now=NOW+timedelta(seconds=11))
        self.assertIsNone(self.claim())

    def test_cannot_complete_expired_or_forged_lease(self):
        self.receive(MID_A)
        lease=self.claim(seconds=10)
        with self.assertRaises(PermissionError):
            self.finish(lease,now=NOW+timedelta(seconds=10))
        with self.assertRaises(PermissionError):
            self.finish(replace(lease,secret="X"*43))
        with self.assertRaises(PermissionError):
            self.finish(replace(lease,generation=100))
        with self.assertRaises(PermissionError):
            self.finish(replace(lease,clinic_id="clinic-b"))
        self.finish(lease)

    def test_wrong_tenant_and_invalid_clock_are_denied(self):
        self.receive(MID_A)
        with self.assertRaises(PermissionError):
            self.claim(clinic="unconfigured")
        with self.assertRaises(ValueError):
            self.claim(clinic="")
        with self.assertRaises(ValueError):
            self.claim(now=datetime(2026,10,21,20))
        for bad in (False,0,9,301,"60"):
            with self.subTest(lease=bad),self.assertRaises(ValueError):
                self.claim(seconds=bad)
        self.assertEqual(self.worker.counts(clinic_id="clinic-a")["claimed"],0)

    def test_no_raw_sender_phone_or_message_in_db(self):
        self.receive(MID_A)
        lease=self.claim()
        self.finish(lease)
        blob=self.path.read_bytes()
        self.assertNotIn(MID_A.encode(),blob)
        self.assertNotIn(lease.secret.encode(),blob)
        self.assertNotIn(b"551199998888",blob)
        with sqlite3.connect(self.path) as db:
            columns=[r[1] for r in db.execute(
                "PRAGMA table_info(meta_mock_work_items)")]
        self.assertFalse(set(columns)&{"patient","sender","phone","message","body"})

    def test_leases_repr_redacts_secrets_and_item_digest(self):
        self.receive(MID_A)
        lease=self.claim()
        description=repr(lease)
        self.assertNotIn(lease.secret,description)
        self.assertNotIn(lease.item_digest,description)

    def test_failure_during_completion_keeps_claimed_state(self):
        self.receive(MID_A)
        lease=self.claim()
        with sqlite3.connect(self.path) as db:
            db.execute("""CREATE TRIGGER stop_mock_finish
                BEFORE UPDATE ON meta_mock_work_items
                WHEN NEW.state='done'
                BEGIN SELECT RAISE(ABORT,'fixture failure'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            self.finish(lease)
        self.assertEqual(self.worker.counts(clinic_id="clinic-a")["claimed"],1)
        with sqlite3.connect(self.path) as db:
            db.execute("DROP TRIGGER stop_mock_finish")
        self.finish(lease)
        self.assertEqual(self.worker.counts(clinic_id="clinic-a")["done"],1)

    def test_worker_foreign_key_blocks_orphaned_claims(self):
        with self.inbox._connection() as db:
            self.assertEqual(db.execute("PRAGMA foreign_keys").fetchone()[0], 1)
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("""INSERT INTO meta_mock_work_items
                    (clinic_id,item_digest,state,generation,
                     lease_secret_hash,lease_expires,completed_at)
                    VALUES (?,?, 'claimed',1,?,?,NULL)""",
                    ("clinic-a", "b"*64, "d"*64, NOW.isoformat()))
        self.assertEqual(self.worker.counts(clinic_id="clinic-a")["claimed"], 0)


    def test_exhausted_leases_are_quarantined_not_retried(self):
        self.receive(MID_A)
        a = self.claim(seconds=10)
        b = self.claim(now=NOW+timedelta(seconds=10),seconds=10)
        c = self.claim(now=NOW+timedelta(seconds=20),seconds=10)
        self.assertEqual([a.generation,b.generation,c.generation],[1,2,3])
        self.assertIsNone(self.claim(now=NOW+timedelta(seconds=30)))
        stats=self.worker.counts(clinic_id="clinic-a")
        self.assertEqual(stats["quarantined"],1)
        self.assertEqual(stats["claimed"],0)
        self.assertEqual(stats["done"],0)
        self.assertEqual(stats["unclaimed"],0)
        self.assertTrue(stats["manual_review_required"])
        with self.assertRaises(PermissionError):
            self.finish(c,now=NOW+timedelta(seconds=30))
        self.assertIsNone(self.claim(now=NOW+timedelta(hours=3)))
        self.assertFalse(self.worker.counts(clinic_id="clinic-b")
                         ["manual_review_required"])

    def test_quarantine_survives_restart_and_new_work_flows(self):
        self.receive(MID_A)
        for seconds in (0,10,20):
            self.assertIsNotNone(self.claim(
                now=NOW+timedelta(seconds=seconds), seconds=10))
        self.assertIsNone(self.claim(now=NOW+timedelta(seconds=30)))
        self.inbox=MockMetaDurableInbox(self.path,**self.kwargs)
        self.worker=SyntheticMetaInboxWorker(self.inbox,max_attempts=10)
        self.assertIsNone(self.claim(now=NOW+timedelta(seconds=40)))
        self.receive(MID_B)
        new=self.claim(now=NOW+timedelta(seconds=41))
        self.assertIsNotNone(new)
        self.assertEqual(new.generation,1)
        self.finish(new,now=NOW+timedelta(seconds=42))
        stats=self.worker.counts(clinic_id="clinic-a")
        self.assertEqual(stats["quarantined"],1)
        self.assertEqual(stats["done"],1)
        self.assertEqual(stats["received_synthetic"],2)

    def test_max_attempts_one_quarantines_at_first_expiry(self):
        self.worker=SyntheticMetaInboxWorker(self.inbox,max_attempts=1)
        self.receive(MID_A)
        first=self.claim(seconds=10)
        self.assertIsNotNone(first)
        self.assertIsNone(self.claim(now=NOW+timedelta(seconds=10)))
        self.assertEqual(self.worker.counts(clinic_id="clinic-a")
                         ["quarantined"],1)

    def test_invalid_retry_policy_is_rejected(self):
        for attempts in (True,False,0,11,None,"3",1.0):
            with self.subTest(attempts=attempts),self.assertRaises(ValueError):
                SyntheticMetaInboxWorker(self.inbox,max_attempts=attempts)

    def test_quarantine_contains_no_plaintext_or_payload(self):
        self.worker=SyntheticMetaInboxWorker(self.inbox,max_attempts=1)
        self.receive(MID_A)
        self.claim(seconds=10)
        self.claim(now=NOW+timedelta(seconds=10))
        raw=self.path.read_bytes()
        self.assertNotIn(MID_A.encode(),raw)
        self.assertNotIn(b"551199998888",raw)
        with sqlite3.connect(self.path) as db:
            item=db.execute("SELECT clinic_id,item_digest,reason FROM meta_mock_quarantine").fetchone()
        self.assertEqual(item[0],"clinic-a")
        self.assertEqual(len(item[1]),64)
        self.assertEqual(item[2],"lease_expiry_limit")

    def test_worker_cannot_accept_other_inbox_objects(self):
        with self.assertRaises(TypeError):
            SyntheticMetaInboxWorker(object())

    def test_no_duplicate_done_after_new_batch_arrival(self):
        self.receive(MID_A)
        old=self.claim()
        self.finish(old)
        self.receive(MID_B)
        next_item=self.claim()
        self.assertIsNotNone(next_item)
        self.assertNotEqual(next_item.item_digest,old.item_digest)
        self.assertEqual(self.worker.counts(clinic_id="clinic-a")["done"],1)
        self.assertEqual(self.worker.counts(clinic_id="clinic-a")["claimed"],1)


if __name__=="__main__":
    unittest.main()
