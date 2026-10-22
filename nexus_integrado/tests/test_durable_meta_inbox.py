"""Technical inbox regression suite: synthetic events only, no external requests."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import hmac
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from nexus_adaptacao.durable_meta_inbox import DurableMetaInbox

APP = b"fictional-meta-app-secret-please-never-deploy" + b"x"*16
KEY = b"separate-fictional-inbox-digest-secret" + b"y"*16
ROUTES = {"clinic-a": "12345678901", "clinic-b": "12345678902"}
PHONE = "12345678901"
NOW = 1792600000


def message(mid="wamid.fictional.in1", sender="5511999887766", option="nexus.option.abc",
            context="wamid.fictional.out1"):
    return {"id": mid, "from": sender, "timestamp": str(NOW), "type": "interactive",
            "context": {"id": context}, "interactive": {
                "type": "button_reply", "button_reply": {"id": option}}}


def status(mid="wamid.fictional.out1", state="delivered", timestamp=NOW):
    return {"id": mid, "status": state, "timestamp": str(timestamp)}


def envelope(*, msgs=None, statuses=None, phone=PHONE):
    value = {"messaging_product": "whatsapp", "metadata": {"phone_number_id": phone}}
    if msgs is not None:
        value["messages"] = msgs
    if statuses is not None:
        value["statuses"] = statuses
    return {"object": "whatsapp_business_account", "entry": [
        {"changes": [{"field": "messages", "value": value}]}]}


def signed(payload):
    raw = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode()
    return raw, "sha256=" + hmac.new(APP, raw, hashlib.sha256).hexdigest()


class DurableMetaInboxTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "inbox.db"
        self.inbox = DurableMetaInbox(self.path, digest_key=KEY, max_attempts=3)

    def ingest(self, obj, *, signature=None):
        raw, signed_sig = signed(obj)
        return self.inbox.ingest(raw, signature if signature is not None else signed_sig,
                                 app_secret=APP, clinic_phone_ids=ROUTES, now=NOW)

    def test_status_batch_committed_then_persisted_on_restart(self):
        result = self.ingest(envelope(statuses=[status()]))
        self.assertEqual(result["queued"], 1)
        self.assertFalse(result["http_ack_authorized"])
        other = DurableMetaInbox(self.path, digest_key=KEY)
        self.assertEqual(other.states("clinic-a"), {"queued": 1})
        self.assertEqual(other.states("clinic-b"), {})

    def test_duplicate_idempotent_after_restart(self):
        obj = envelope(statuses=[status()])
        self.ingest(obj)
        other = DurableMetaInbox(self.path, digest_key=KEY)
        raw, sig = signed(obj)
        result = other.ingest(raw, sig, app_secret=APP, clinic_phone_ids=ROUTES, now=NOW)
        self.assertEqual((result["queued"], result["duplicates"]), (0, 1))

    def test_patient_sender_and_button_never_persist_plaintext(self):
        secret_phone = "5511912345678"
        secret_option = "nexus.option.hidden987"
        self.ingest(envelope(msgs=[message(sender=secret_phone, option=secret_option)]))
        job = self.inbox.claim("clinic-a", now=NOW)
        self.assertEqual(job["kind"], "selection")
        self.assertNotIn(secret_phone, repr(job))
        self.assertNotIn(secret_option, repr(job))
        raw_db = self.path.read_bytes()
        self.assertNotIn(secret_phone.encode(), raw_db)
        self.assertNotIn(secret_option.encode(), raw_db)
        self.assertNotIn(b"wamid.fictional.in1", raw_db)

    def test_signature_forgery_refused_before_insert(self):
        with self.assertRaises(PermissionError):
            self.ingest(envelope(statuses=[status()]), signature="sha256="+"0"*64)
        self.assertEqual(self.inbox.states("clinic-a"), {})

    def test_wrong_clinic_channel_rejected(self):
        with self.assertRaises(PermissionError):
            self.ingest(envelope(statuses=[status()], phone="99999999999"))
        self.assertEqual(self.inbox.states("clinic-a"), {})

    def test_signed_duplicate_json_key_rejected(self):
        raw, _ = signed(envelope(statuses=[status()]))
        raw = raw.replace(b'"object":"whatsapp_business_account"',
                          b'"object":"whatsapp_business_account","object":"whatsapp_business_account"')
        sig = "sha256="+hmac.new(APP, raw, hashlib.sha256).hexdigest()
        with self.assertRaises(ValueError):
            self.inbox.ingest(raw, sig, app_secret=APP, clinic_phone_ids=ROUTES, now=NOW)
        self.assertEqual(self.inbox.states("clinic-a"), {})

    def test_text_with_clinical_content_rejected_without_storing(self):
        obj = envelope(msgs=[message()])
        obj["entry"][0]["changes"][0]["value"]["messages"].append(
            {"id":"wamid.fictional.text1", "from":"5511111111111", "timestamp":str(NOW),
             "type":"text", "text":{"body":"Private diagnosis: X"}})
        with self.assertRaises(ValueError):
            self.ingest(obj)
        self.assertEqual(self.inbox.states("clinic-a"), {})
        if self.path.exists():
            self.assertNotIn(b"Private diagnosis", self.path.read_bytes())

    def test_bad_second_item_cannot_commit_first_item(self):
        items = [status(), status(state="not-a-status", mid="wamid.fictional.out2")]
        with self.assertRaises(ValueError):
            self.ingest(envelope(statuses=items))
        self.assertEqual(self.inbox.states("clinic-a"), {})

    def test_mixed_status_and_message_batch_denied(self):
        with self.assertRaises(ValueError):
            self.ingest(envelope(statuses=[status()], msgs=[message()]))

    def test_interactive_message_collision_denied(self):
        self.ingest(envelope(msgs=[message()]))
        with self.assertRaises(ValueError):
            self.ingest(envelope(msgs=[message(option="nexus.option.different")]))
        self.assertEqual(self.inbox.states("clinic-a"), {"queued": 1})

    def test_delivery_state_events_not_confused_with_message_dedup(self):
        self.ingest(envelope(statuses=[status(state="sent"),status(state="read")]))
        self.assertEqual(self.inbox.states("clinic-a"), {"queued": 2})

    def test_fenced_lease_ack_and_no_repeat(self):
        self.ingest(envelope(statuses=[status()]))
        job = self.inbox.claim("clinic-a", now=NOW, ttl=30)
        self.assertEqual(self.inbox.finish("clinic-a",job["event_key"],job["lease_token"],
                                          now=NOW+1,successful=True), "done")
        self.assertIsNone(self.inbox.claim("clinic-a", now=NOW+3))
        with self.assertRaises(PermissionError):
            self.inbox.finish("clinic-a",job["event_key"],job["lease_token"],
                              now=NOW+4,successful=True)

    def test_retry_after_expiration_supersedes_old_lease(self):
        self.ingest(envelope(statuses=[status()]))
        first = self.inbox.claim("clinic-a", now=NOW, ttl=10)
        next_job = self.inbox.claim("clinic-a", now=NOW+11, ttl=10)
        self.assertEqual(first["event_key"],next_job["event_key"])
        self.assertNotEqual(first["lease_token"],next_job["lease_token"])
        with self.assertRaises(PermissionError):
            self.inbox.finish("clinic-a",first["event_key"],first["lease_token"],
                              now=NOW+12,successful=True)
        self.assertEqual(self.inbox.finish("clinic-a",next_job["event_key"],
                         next_job["lease_token"],now=NOW+12,successful=True),"done")

    def test_bounded_retries_then_quarantine(self):
        self.ingest(envelope(statuses=[status()]))
        for attempt in range(3):
            job = self.inbox.claim("clinic-a", now=NOW+attempt*2)
            state = self.inbox.finish("clinic-a", job["event_key"],job["lease_token"],
                                      now=NOW+attempt*2+1, successful=False)
        self.assertEqual(state,"quarantined")
        self.assertIsNone(self.inbox.claim("clinic-a",now=NOW+100))

    def test_other_clinic_cannot_ack_foreign_event(self):
        self.ingest(envelope(statuses=[status()]))
        job=self.inbox.claim("clinic-a",now=NOW)
        with self.assertRaises(PermissionError):
            self.inbox.finish("clinic-b",job["event_key"],job["lease_token"],
                              now=NOW+1,successful=True)
        self.assertEqual(self.inbox.states("clinic-a"),{"leased":1})

    def test_parallel_same_event_queues_once(self):
        raw,sig=signed(envelope(statuses=[status()]))
        def run(_):
            return DurableMetaInbox(self.path,digest_key=KEY).ingest(
                raw,sig,app_secret=APP,clinic_phone_ids=ROUTES,now=NOW)
        with ThreadPoolExecutor(max_workers=5) as pool:
            results=list(pool.map(run,range(12)))
        self.assertEqual(sum(r["queued"] for r in results),1)
        self.assertEqual(sum(r["duplicates"] for r in results),11)

    def test_parallel_claim_has_one_winner(self):
        self.ingest(envelope(statuses=[status()]))
        with ThreadPoolExecutor(max_workers=4) as pool:
            jobs=list(pool.map(lambda _: self.inbox.claim("clinic-a",now=NOW),range(8)))
        self.assertEqual(sum(j is not None for j in jobs),1)

    def test_private_file_mode(self):
        self.ingest(envelope(statuses=[status()]))
        self.assertEqual(self.path.stat().st_mode & 0o777,0o600)

    def test_world_readable_existing_db_rejected(self):
        self.path.write_bytes(b"")
        self.path.chmod(0o644)
        with self.assertRaises(PermissionError):
            self.ingest(envelope(statuses=[status()]))

    def test_in_memory_db_and_short_digest_secret_rejected(self):
        with self.assertRaises(ValueError):
            DurableMetaInbox(":memory:",digest_key=KEY)
        with self.assertRaises(ValueError):
            DurableMetaInbox(self.path,digest_key=b"weak")


if __name__ == "__main__":
    unittest.main()
