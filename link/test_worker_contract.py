"""Offline contract tests using a local, TEST-ONLY transactional SQLite ledger."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import asdict, replace
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import unittest

from task_queue import Task, eligible
from worker_contract import (ContractError, Lease, MAX_EVENT_BYTES, WorkerEvent,
                             apply_event, decode_worker_event)


class SQLiteFixture:
    """Reference test adapter, not a deployment or a second task queue.

    Each transaction uses a separate connection, so thread races exercise the
    database lock rather than a Python mutex. Grants here model LINK's future
    atomic coordinator API; they do not implement its scheduling policy.
    """
    def __init__(self, path):
        self.path = path
        self.fail_after_receipt = False
        with sqlite3.connect(path) as conn:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS leases (
                    task_id TEXT PRIMARY KEY, body TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS receipts (
                    event_id TEXT PRIMARY KEY, digest TEXT NOT NULL,
                    body TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS grants (
                    task_id TEXT, attempt INTEGER, body TEXT NOT NULL,
                    PRIMARY KEY (task_id, attempt));
            """)

    @contextmanager
    def transaction(self):
        conn = sqlite3.connect(self.path, timeout=5)
        try:
            conn.execute("BEGIN IMMEDIATE")
            yield SQLiteTransaction(conn, self.fail_after_receipt)
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()

    def grant(self, lease, now):
        with self.transaction() as tx:
            previous = tx.lease(lease.task_id)
            if previous and (previous.lease_until > now or
                             previous.status in ("succeeded", "failed") or
                             lease.attempt != previous.attempt + 1):
                raise ContractError("claim_conflict")
            if not previous and lease.attempt != 1:
                raise ContractError("claim_conflict")
            tx.conn.execute("INSERT INTO grants VALUES (?, ?, ?)",
                            (lease.task_id, lease.attempt, json.dumps(asdict(lease))))
            tx.save_lease(lease)

    def read(self, task_id):
        with self.transaction() as tx:
            return tx.lease(task_id)


class SQLiteTransaction:
    def __init__(self, conn, fail):
        self.conn, self.fail = conn, fail

    def receipt(self, event_id):
        row = self.conn.execute("SELECT digest FROM receipts WHERE event_id=?",
                                (event_id,)).fetchone()
        return row[0] if row else None

    def lease(self, task_id):
        row = self.conn.execute("SELECT body FROM leases WHERE task_id=?",
                                (task_id,)).fetchone()
        return Lease(**json.loads(row[0])) if row else None

    def save_lease(self, lease):
        self.conn.execute("INSERT OR REPLACE INTO leases VALUES (?, ?)",
                          (lease.task_id, json.dumps(asdict(lease))))

    def record(self, event, lease):
        self.conn.execute("INSERT INTO receipts VALUES (?, ?, ?)",
                          (event.event_id, event.digest(), json.dumps(asdict(event))))
        if self.fail:
            raise RuntimeError("injected_test_failure")
        self.save_lease(lease)


class WorkerContractTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = str(Path(self.tmp.name) / "ledger.sqlite")
        self.db = SQLiteFixture(self.path)
        # The prototype's issue identity is namespaced, not confused with titles.
        self.task = "github:owner/repo:46"
        self.lease = Lease(self.task, "worker-a", 1, 1100)
        self.db.grant(self.lease, 1000)
        self.event = WorkerEvent(self.task, "worker-a", "evt-1", 1100, 1, 1000, "running")

    def send(self, event=None, **kwargs):
        options = dict(verified_agent_id="worker-a",
                       authorized_task_ids=frozenset([self.task]), now=1000)
        options.update(kwargs)
        now = options.pop("now")
        options.setdefault("clock", lambda: now)
        return apply_event(self.db, event or self.event, **options)

    def rejects(self, code, event=None, **kwargs):
        with self.assertRaisesRegex(ContractError, "^" + code + "$"):
            self.send(event, **kwargs)

    def race(self, functions):
        barrier = threading.Barrier(len(functions))
        def run(fn):
            barrier.wait()
            try:
                return fn()
            except ContractError as error:
                return str(error)
        with ThreadPoolExecutor(max_workers=len(functions)) as pool:
            return list(pool.map(run, functions))

    def test_required_envelope_rejects_bad_values(self):
        for field, value in [("attempt", True), ("timestamp", -1),
                             ("lease_until", 0), ("event_id", "secret\nvalue"),
                             ("status", "claimed"), ("agent_id", "")]:
            with self.subTest(field=field), self.assertRaises(ContractError):
                replace(self.event, **{field: value})
        with self.assertRaises(TypeError):
            WorkerEvent(**{k: v for k, v in asdict(self.event).items() if k != "event_id"})

    def test_identity_and_task_authorization_fail_closed(self):
        self.rejects("unauthorized", verified_agent_id="worker-b")
        self.rejects("unauthorized", authorized_task_ids=frozenset())
        self.assertEqual(self.db.read(self.task).status, "claimed")

    def test_durable_duplicate_after_reopen_and_expiry(self):
        self.assertEqual(self.send(), "accepted")
        self.db = SQLiteFixture(self.path)
        self.assertEqual(self.send(now=1200), "duplicate")
        self.rejects("unauthorized", verified_agent_id="worker-b")
        self.rejects("event_id_conflict", replace(self.event, timestamp=1001))

    def test_simultaneous_duplicate_has_one_acceptance(self):
        self.assertCountEqual(self.race([self.send, self.send]), ["accepted", "duplicate"])

    def test_distinct_concurrent_start_cannot_start_twice(self):
        second = replace(self.event, event_id="evt-2")
        self.assertCountEqual(self.race([self.send, lambda: self.send(second)]),
                              ["accepted", "already_running"])

    def test_heartbeat_and_terminal(self):
        self.send()
        heartbeat = replace(self.event, event_id="hb-1", status="heartbeat",
                            lease_until=1150, timestamp=1030)
        self.assertEqual(self.send(heartbeat, now=1030), "accepted")
        done = replace(heartbeat, event_id="done-1", status="succeeded", timestamp=1040)
        self.assertEqual(self.send(done, now=1040), "accepted")
        self.assertEqual(self.send(done, now=1041), "duplicate")
        self.rejects("terminal_task", replace(done, event_id="done-2"), now=1041)

    def test_heartbeat_requires_running_and_bounded_live_lease(self):
        hb = replace(self.event, status="heartbeat", event_id="hb")
        self.rejects("not_running", hb)
        self.send()
        self.rejects("invalid_renewal", replace(hb, lease_until=1121))
        self.rejects("invalid_renewal", replace(hb, lease_until=1099))
        self.rejects("lease_expired", replace(hb, timestamp=1100), now=1100)

    def test_stale_timestamp_skew_and_mismatched_lease(self):
        self.rejects("clock_skew", replace(self.event, timestamp=1031))
        self.rejects("clock_skew", replace(self.event, timestamp=969))
        self.rejects("lease_mismatch", replace(self.event, lease_until=1099))
        self.send(replace(self.event, timestamp=1001))
        self.rejects("stale_event", replace(self.event, event_id="hb", status="heartbeat"))

    def test_unknown_task_and_forged_attempt(self):
        self.rejects("unknown_task", replace(self.event, task_id="unknown"),
                     authorized_task_ids=frozenset(["unknown"]))
        self.rejects("stale_owner", replace(self.event, attempt=2))

    def test_completion_before_running_rejected(self):
        self.rejects("not_running", replace(self.event, status="succeeded"))
        self.rejects("not_running", replace(self.event, status="failed"))

    def test_failed_is_terminal(self):
        self.send()
        failed = replace(self.event, event_id="failed", status="failed")
        self.assertEqual(self.send(failed), "accepted")
        self.rejects("terminal_task", replace(failed, event_id="failed2"))

    def test_expired_recovery_fences_previous_attempt_including_same_agent(self):
        self.send()
        newer = replace(self.lease, attempt=2, lease_until=1220)
        self.db.grant(newer, 1100)
        stale = replace(self.event, event_id="old-done", status="succeeded", timestamp=1100)
        self.rejects("stale_owner", stale, now=1100)
        current = replace(self.event, attempt=2, event_id="new-start", lease_until=1220,
                          timestamp=1100)
        self.assertEqual(self.send(current, now=1100), "accepted")
        with sqlite3.connect(self.path) as conn:
            self.assertEqual(conn.execute("SELECT attempt FROM grants ORDER BY attempt").fetchall(),
                             [(1,), (2,)])

    def test_concurrent_recovery_fixture_has_one_grant(self):
        a = replace(self.lease, attempt=2, lease_until=1220)
        b = replace(a, agent_id="worker-b")
        self.assertCountEqual(self.race([lambda: self.db.grant(a, 1100),
                                        lambda: self.db.grant(b, 1100)]),
                              [None, "claim_conflict"])

    def test_live_heartbeat_races_recovery_without_reviving_expired_lease(self):
        self.send()
        hb = replace(self.event, event_id="hb", status="heartbeat", timestamp=1100,
                     lease_until=1220)
        newer = replace(self.lease, attempt=2, lease_until=1220)
        result = self.race([lambda: self.send(hb, now=1100),
                            lambda: self.db.grant(newer, 1100)])
        self.assertIsNone(result[1])
        self.assertIn(result[0], ["lease_expired", "stale_owner"])

    def test_partial_record_failure_rolls_back_receipt_and_lease(self):
        self.db.fail_after_receipt = True
        with self.assertRaisesRegex(RuntimeError, "injected_test_failure"):
            self.send()
        self.assertEqual(self.db.read(self.task).status, "claimed")
        self.db.fail_after_receipt = False
        self.assertEqual(self.send(), "accepted")

    def test_clock_is_sampled_inside_transaction(self):
        original_transaction = self.db.transaction
        active = []
        @contextmanager
        def checked_transaction():
            with original_transaction() as tx:
                active.append(True)
                try:
                    yield tx
                finally:
                    active.pop()
        self.db.transaction = checked_transaction
        def clock():
            self.assertTrue(active)
            return 1100
        self.rejects("lease_expired", clock=clock)

    def test_blocking_lease_read_cannot_renew_expired_lease(self):
        self.send()
        server_time = [1099]
        original_transaction = self.db.transaction
        @contextmanager
        def delayed_read_transaction():
            with original_transaction() as tx:
                read_lease = tx.lease
                def delayed_lease(task_id):
                    lease = read_lease(task_id)
                    server_time[0] = 1101
                    return lease
                tx.lease = delayed_lease
                yield tx
        self.db.transaction = delayed_read_transaction
        heartbeat = replace(self.event, event_id="delayed-hb", status="heartbeat",
                            timestamp=1099, lease_until=1200)
        self.rejects("lease_expired", heartbeat, clock=lambda: server_time[0])
        with original_transaction() as tx:
            self.assertIsNone(tx.receipt("delayed-hb"))
            self.assertEqual(tx.lease(self.task).lease_until, 1100)

    def test_prototype_priority_unmodified(self):
        tasks = [Task(107, "Integration", "P1"), Task(46, "Pilot", "P0")]
        self.assertEqual([task.issue for task in eligible(tasks, set(), set())], [46, 107])


class WorkerDecoderTests(unittest.TestCase):
    def setUp(self):
        self.event = WorkerEvent("github:owner/repo:46", "worker-a", "evt-1",
                                 1100, 1, 1000, "running")
        self.body = json.dumps(asdict(self.event)).encode("utf-8")

    def rejects(self, raw, code):
        with self.assertRaises(ContractError) as error:
            decode_worker_event(raw)
        self.assertEqual(str(error.exception), code)

    def test_valid_envelope_roundtrips_and_preserves_digest(self):
        decoded = decode_worker_event(self.body)
        self.assertEqual(decoded, self.event)
        self.assertEqual(decoded.digest(), self.event.digest())

    def test_byte_bound_and_type(self):
        padded = self.body + b" " * (MAX_EVENT_BYTES - len(self.body))
        self.assertEqual(decode_worker_event(padded), self.event)
        self.rejects(padded + b" ", "invalid_body_size")
        self.rejects(b"", "invalid_body_size")
        self.rejects(self.body.decode(), "invalid_body_type")

    def test_bad_utf8_json_and_deep_structure_are_safe(self):
        for raw in (b"\xffprivate-token", b'{"private-token":',
                    b"[" * 1000 + b"0" + b"]" * 1000):
            with self.subTest(size=len(raw)):
                # A deep array either hits the parser recursion bound or is
                # decoded then rejected for not being an envelope object.
                with self.assertRaises(ContractError) as error:
                    decode_worker_event(raw)
                self.assertIn(str(error.exception), ("invalid_json", "invalid_fields"))
                self.assertNotIn("private-token", str(error.exception))

    def test_duplicate_including_escaped_key_is_rejected(self):
        self.rejects(self.body[:-1] + b', "task_id": "other"}', "duplicate_field")
        self.rejects(self.body[:-1] + b', "task_\\u0069d": "other"}', "duplicate_field")

    def test_missing_unknown_and_nonobject_fields(self):
        missing = asdict(self.event)
        del missing["timestamp"]
        extra = {**asdict(self.event), "private-token": "do-not-log"}
        for body in (missing, extra, [], None, "private-token", 12):
            with self.subTest(kind=type(body).__name__):
                self.rejects(json.dumps(body).encode(), "invalid_fields")

    def test_nonstandard_json_numbers_rejected(self):
        for value in ("NaN", "Infinity", "-Infinity"):
            self.rejects(self.body.replace(b'1000', value.encode()),
                         "invalid_json_constant")

    def test_domain_validation_reused_for_bad_scalars_and_structures(self):
        cases = [("timestamp", True, "invalid_integer"),
                 ("attempt", 1.0, "invalid_integer"),
                 ("lease_until", 2**63, "invalid_integer"),
                 ("timestamp", -1, "invalid_integer"),
                 ("timestamp", 1e100, "invalid_integer"),
                 ("task_id", {"nested": "private-token"}, "invalid_identifier"),
                 ("agent_id", ["worker-a"], "invalid_identifier"),
                 ("status", {"nested": []}, "invalid_status")]
        for field, value, code in cases:
            with self.subTest(field=field, value_type=type(value).__name__):
                body = {**asdict(self.event), field: value}
                self.rejects(json.dumps(body).encode(), code)


if __name__ == "__main__":
    unittest.main()
