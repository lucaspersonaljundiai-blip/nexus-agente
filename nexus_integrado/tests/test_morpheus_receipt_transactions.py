"""Independent SQLite crash/fault review of PR #41; NOT PostgreSQL/Meta proof.

The ledger's returned snapshot is provisional until its caller commits. These
tests use separate connections/processes and abrupt exits (no Python cleanup).
SQLite placeholders are adapted; PostgreSQL SQL/concurrency remain unverified.
No webhook, network, provider, credentials or production database is used.
"""
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest

from nexus_adaptacao import family_pilot_receipts as ledger


ARGS = dict(clinic_id="morpheus-fixture", phone_id="1368227223044885",
            sender_digest="a" * 64, provider_id="wamid.MORPHEUS_FIXTURE",
            digest_key=b"fixture-key-not-a-secret-12345678")
EVENT = "b" * 64


class FaultCursor:
    def __init__(self, db, fail_at=None, after=False):
        self.cursor = db.cursor()
        self.fail_at = fail_at
        self.after = after
        self.executions = 0

    def execute(self, sql, args=()):
        self.executions += 1
        fail = self.executions == self.fail_at
        if fail and not self.after:
            raise RuntimeError("fixture SQL failure")
        result = self.cursor.execute(sql.replace("%s", "?"), args)
        if fail:
            raise RuntimeError("fixture SQL acknowledgement lost")
        return result

    def fetchone(self):
        return self.cursor.fetchone()

    def fetchall(self):
        return self.cursor.fetchall()


_CHILD = r'''
import json, os, sqlite3, sys
from test_morpheus_receipt_transactions import ARGS, EVENT, FaultCursor, ledger
db = sqlite3.connect(sys.argv[1])
db.execute("PRAGMA foreign_keys=ON")
cur = FaultCursor(db)
mode = sys.argv[2]
if mode == "inspect":
    result = ledger.inspect_reply_receipts(cur, clinic_id=ARGS["clinic_id"],
                                          event_digest=EVENT)
    print(json.dumps(result))
    db.close()
    sys.exit(0)
if mode != "orphan_then_uncommitted_bind":
    ledger.bind_accepted_reply(cur, event_digest=EVENT, **ARGS)
ledger.record_verified_receipt(cur, provider_state="delivered", **ARGS)
if mode in ("committed", "orphan_then_uncommitted_bind"):
    db.commit()
if mode == "orphan_then_uncommitted_bind":
    ledger.bind_accepted_reply(cur, event_digest=EVENT, **ARGS)
os._exit(73)  # No close/finally/context-manager rollback or flushing.
'''


class MorpheusReceiptTransactionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "offline-fixture.sqlite"
        self.db = sqlite3.connect(self.path)
        self.addCleanup(self.db.close)
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.execute("""CREATE TABLE nexus_family_pilot_events (
            clinic_id TEXT, event_digest TEXT, sender_digest TEXT,
            delivery_state TEXT, PRIMARY KEY (clinic_id, event_digest))""")
        ledger.install_schema(FaultCursor(self.db))
        self.db.execute("INSERT INTO nexus_family_pilot_events VALUES (?,?,?,?)",
                        (ARGS["clinic_id"], EVENT, ARGS["sender_digest"], "attempted"))
        self.db.commit()

    def bind(self, cur=None, event=EVENT):
        return ledger.bind_accepted_reply(cur or FaultCursor(self.db),
                                          event_digest=event, **ARGS)

    def receipt(self, cur=None, state="delivered"):
        return ledger.record_verified_receipt(cur or FaultCursor(self.db),
                                              provider_state=state, **ARGS)

    def inspect_external(self):
        db = sqlite3.connect(self.path)
        try:
            return ledger.inspect_reply_receipts(FaultCursor(db),
                                                 clinic_id=ARGS["clinic_id"],
                                                 event_digest=EVENT)
        finally:
            db.close()

    def rows(self, table):
        # Only fixed fixture table names, never user input.
        return self.db.execute("SELECT * FROM " + table).fetchall()

    def child(self, mode):
        root = Path(__file__).resolve().parents[1]
        env = dict(os.environ, PYTHONPATH=os.pathsep.join((str(root), str(root / "tests"))),
                   PYTHONDONTWRITEBYTECODE="1")
        result = subprocess.run([sys.executable, "-c", _CHILD, str(self.path), mode],
                                env=env, capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 0 if mode == "inspect" else 73,
                         result.stderr)
        self.assertEqual(result.stderr, "")
        return json.loads(result.stdout) if mode == "inspect" else None

    def test_provisional_delivery_is_invisible_to_other_connection_until_commit(self):
        self.bind()
        provisional = self.receipt()
        self.assertTrue(provisional["delivery_confirmed"])
        self.assertFalse(self.inspect_external()["correlated"])
        self.db.commit()
        self.assertEqual(self.inspect_external(), provisional)

    def test_every_bind_sql_failure_rolls_back_and_preserves_committed_orphan(self):
        self.receipt()
        self.db.commit()
        before = self.rows("nexus_family_reply_receipts")
        # Discover SQL boundaries with a successful, rolled-back transaction.
        probe = FaultCursor(self.db)
        self.bind(probe)
        self.db.rollback()
        self.assertGreater(probe.executions, 0)
        for step in range(1, probe.executions + 1):
            for after in (False, True):
                with self.subTest(step=step, after=after):
                    with self.assertRaises(RuntimeError):
                        with self.db:
                            self.bind(FaultCursor(self.db, step, after))
                    self.assertFalse(self.inspect_external()["correlated"])
                    self.assertEqual(self.rows("nexus_family_reply_refs"), [])
                    self.assertEqual(self.rows("nexus_family_reply_receipts"), before)

    def test_every_receipt_sql_failure_preserves_committed_binding_and_sent(self):
        self.bind()
        self.receipt(state="sent")
        self.db.commit()
        before = self.inspect_external()
        probe = FaultCursor(self.db)
        self.receipt(probe)
        self.db.rollback()
        self.assertGreater(probe.executions, 0)
        for step in range(1, probe.executions + 1):
            for after in (False, True):
                with self.subTest(step=step, after=after):
                    with self.assertRaises(RuntimeError):
                        with self.db:
                            self.receipt(FaultCursor(self.db, step, after))
                    self.assertEqual(self.inspect_external(), before)
                    self.assertEqual(before["observed_states"], ["sent"])
                    self.assertFalse(before["delivery_confirmed"])

    def test_conflicting_bind_rolls_back_receipt_written_in_same_transaction(self):
        self.bind()
        other_event = "c" * 64
        self.db.execute("INSERT INTO nexus_family_pilot_events VALUES (?,?,?,?)",
                        (ARGS["clinic_id"], other_event, ARGS["sender_digest"], "attempted"))
        self.db.commit()
        before = self.inspect_external()
        with self.assertRaisesRegex(ValueError, "Conflicting reply association"):
            with self.db:
                self.receipt()
                self.bind(event=other_event)
        self.assertEqual(self.inspect_external(), before)
        self.assertEqual(self.rows("nexus_family_reply_receipts"), [])

    def test_abrupt_exit_before_commit_leaves_no_correlation_or_receipt(self):
        self.child("uncommitted")
        result = self.child("inspect")
        self.assertFalse(result["correlated"])
        self.assertFalse(result["delivery_confirmed"])
        self.assertFalse(result["retry_allowed"])
        self.assertEqual(self.rows("nexus_family_reply_refs"), [])
        self.assertEqual(self.rows("nexus_family_reply_receipts"), [])

    def test_abrupt_exit_after_commit_survives_fresh_reader_process(self):
        self.child("committed")
        result = self.child("inspect")
        self.assertTrue(result["correlated"])
        self.assertTrue(result["delivery_confirmed"])
        self.assertEqual(result["event_digest"], EVENT)
        self.assertEqual(result["observed_states"], ["delivered"])
        self.assertFalse(result["retry_allowed"])

    def test_committed_orphan_survives_crash_during_bind_then_reconciles(self):
        self.child("orphan_then_uncommitted_bind")
        self.assertFalse(self.child("inspect")["delivery_confirmed"])
        self.assertEqual(len(self.rows("nexus_family_reply_receipts")), 1)
        self.assertEqual(self.rows("nexus_family_reply_refs"), [])
        with self.db:
            self.bind()
        self.assertTrue(self.child("inspect")["delivery_confirmed"])

    def test_replay_in_fresh_process_does_not_duplicate_committed_evidence(self):
        self.child("committed")
        before = self.child("inspect")
        self.child("committed")
        self.assertEqual(self.child("inspect"), before)
        self.assertEqual(len(self.rows("nexus_family_reply_refs")), 1)
        self.assertEqual(len(self.rows("nexus_family_reply_receipts")), 1)
        self.assertEqual(self.db.execute("SELECT delivery_state FROM nexus_family_pilot_events")
                         .fetchone(), ("attempted",))


if __name__ == "__main__":
    unittest.main()
