"""Opt-in receipt tests against a pre-created disposable PostgreSQL 16 cluster.

Never creates/stops a server, accepts a DSN, or contacts Render/Meta/Google.
Real database tests are deliberately outside default offline test discovery.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import re
import threading
import unittest
import uuid

MARKER = "morpheus-receipt-local-synthetic-v1"
DBNAME = "nexus_receipt_lab"
OWNER = "nexus_receipt_owner"
PORT = 55441
ARGS = dict(clinic_id="fixture", phone_id="1368227223044885",
            sender_digest="a" * 64, provider_id="wamid.RECEIPT_PG_FIXTURE",
            digest_key=b"synthetic-review-key-123456789012")
EVENT = "b" * 64


def validate_local_opt_in(root, *, opt_in, uid, env):
    if opt_in != MARKER:
        raise RuntimeError("Explicit synthetic-only opt-in required")
    if uid == 0:
        raise RuntimeError("Requires the disposable cluster's non-root OS owner")
    if any(key.startswith("PG") for key in env):
        raise RuntimeError("Remove ambient PG connection settings for this review")
    root = Path(root)
    if root.is_symlink() or root.resolve().name != "morpheus-receipt-pg-lab":
        raise RuntimeError("Dedicated local lab directory required")
    root = root.resolve()
    marker = root / "LOCAL_SYNTHETIC_ONLY"
    if (marker.is_symlink() or not marker.is_file() or
            marker.read_text().strip() != MARKER or (root / "data").is_symlink()):
        raise RuntimeError("Disposable cluster marker required")
    if root.stat().st_uid != uid or (root / "data").stat().st_uid != uid:
        raise RuntimeError("Lab and cluster must belong to the current OS user")
    return root


def verify_target(db, root):
    """Read-only identity/durability checks before any schema mutation."""
    identity = db.execute("SELECT current_database(), current_user").fetchone()
    if identity != (DBNAME, OWNER):
        raise RuntimeError("Unexpected disposable database identity")
    expected = {"listen_addresses": "127.0.0.1", "port": str(PORT),
                "unix_socket_directories": "", "fsync": "on",
                "synchronous_commit": "on", "full_page_writes": "on",
                "default_transaction_isolation": "read committed"}
    for setting, wanted in expected.items():
        if db.execute("SHOW " + setting).fetchone()[0] != wanted:
            raise RuntimeError("Local cluster isolation/durability check failed")
    version = int(db.execute("SHOW server_version_num").fetchone()[0])
    if not 160000 <= version < 170000:
        raise RuntimeError("Reviewed PostgreSQL major version is 16")
    if Path(db.execute("SHOW data_directory").fetchone()[0]).resolve() != root / "data":
        raise RuntimeError("Connected cluster is not the marked disposable cluster")


class LocalDatabase:
    def __init__(self, root, connect):
        self.root = root
        self.connect = connect

    def open(self):
        db = self.connect(host="127.0.0.1", hostaddr="127.0.0.1", port=PORT,
                          dbname=DBNAME, user=OWNER, password="", passfile=os.devnull,
                          sslmode="disable", gssencmode="disable", connect_timeout=3,
                          application_name="morpheus_receipt_synthetic_review",
                          options="-c statement_timeout=5000 -c lock_timeout=3000",
                          autocommit=False)
        try:
            verify_target(db, self.root)
            db.rollback()
            return db
        except BaseException:
            db.close()
            raise


def schema_sql(schema):
    if not re.fullmatch(r"morpheus_receipt_[0-9a-f]{32}", schema):
        raise ValueError("Invalid private fixture schema")
    return '"' + schema + '"'


def real_suite(database):
    # No DB driver or ledger imported until explicit local validation succeeds.
    from nexus_adaptacao import family_pilot_receipts as ledger

    class ReceiptPostgresTests(unittest.TestCase):
        def setUp(self):
            self.schema = "morpheus_receipt_" + uuid.uuid4().hex
            self.quoted = schema_sql(self.schema)
            with database.open() as db:
                db.execute("CREATE SCHEMA " + self.quoted)
                db.execute("SET LOCAL search_path TO " + self.quoted)
                db.execute("""CREATE TABLE nexus_family_pilot_events (
                    clinic_id TEXT NOT NULL, event_digest TEXT NOT NULL,
                    sender_digest TEXT NOT NULL, delivery_state TEXT NOT NULL,
                    PRIMARY KEY (clinic_id, event_digest))""")
                ledger.install_schema(db.cursor())
                db.execute("INSERT INTO nexus_family_pilot_events VALUES (%s,%s,%s,%s)",
                           (ARGS["clinic_id"], EVENT, ARGS["sender_digest"], "attempted"))
            self.addCleanup(self.drop_owned_schema)

        def drop_owned_schema(self):
            # Only the unique schema whose creation committed in this test.
            with database.open() as db:
                db.execute("DROP SCHEMA " + self.quoted + " CASCADE")

        def open(self):
            db = database.open()
            try:
                db.execute("SET LOCAL search_path TO " + self.quoted)
                return db
            except BaseException:
                db.close()
                raise

        def bind(self, db, **changes):
            return ledger.bind_accepted_reply(db.cursor(), event_digest=EVENT,
                                              **(ARGS | changes))

        def receipt(self, db, state="delivered", **changes):
            return ledger.record_verified_receipt(db.cursor(), provider_state=state,
                                                  **(ARGS | changes))

        def inspect(self):
            with self.open() as db:
                return ledger.inspect_reply_receipts(db.cursor(),
                    clinic_id=ARGS["clinic_id"], event_digest=EVENT)

        def race(self, operations):
            barrier = threading.Barrier(len(operations), timeout=10)
            def worker(op):
                with self.open() as db:
                    barrier.wait()
                    return op(db)
            # Each worker uses its own actual psycopg connection/transaction.
            with ThreadPoolExecutor(max_workers=len(operations)) as executor:
                futures = [executor.submit(worker, op) for op in operations]
                return [future.result(timeout=20) for future in futures]

        def test_commit_is_required_for_external_visibility(self):
            with self.open() as db:
                self.bind(db)
                self.assertTrue(self.receipt(db)["delivery_confirmed"])
                self.assertFalse(self.inspect()["correlated"])
            self.assertTrue(self.inspect()["delivery_confirmed"])

        def test_rollback_discards_receipt_and_binding(self):
            with self.assertRaisesRegex(RuntimeError, "fixture rollback"):
                with self.open() as db:
                    self.bind(db)
                    self.receipt(db)
                    raise RuntimeError("fixture rollback")
            self.assertFalse(self.inspect()["correlated"])
            with self.open() as db:
                self.assertEqual(db.execute("SELECT COUNT(*) FROM nexus_family_reply_receipts")
                                 .fetchone()[0], 0)

        def test_concurrent_duplicate_bindings_are_idempotent(self):
            self.race([self.bind] * 4)
            with self.open() as db:
                self.assertEqual(db.execute("SELECT COUNT(*) FROM nexus_family_reply_refs")
                                 .fetchone()[0], 1)

        def test_concurrent_duplicate_receipts_are_idempotent(self):
            with self.open() as db:
                self.bind(db)
            self.race([self.receipt] * 4)
            with self.open() as db:
                self.assertEqual(db.execute("SELECT COUNT(*) FROM nexus_family_reply_receipts")
                                 .fetchone()[0], 1)
            self.assertTrue(self.inspect()["delivery_confirmed"])

        def test_competing_provider_bindings_have_one_winner(self):
            def attempt(db, provider):
                try:
                    self.bind(db, provider_id=provider)
                    return "bound"
                except ValueError:
                    db.rollback()
                    return "conflict"
            results = self.race([lambda db: attempt(db, "wamid.FIRST"),
                                 lambda db: attempt(db, "wamid.SECOND")])
            self.assertCountEqual(results, ["bound", "conflict"])
            self.assertFalse(self.inspect()["delivery_confirmed"])

        def test_binding_racing_receipt_converges_after_both_commits(self):
            self.race([self.bind, self.receipt])
            result = self.inspect()
            self.assertTrue(result["delivery_confirmed"])
            self.assertFalse(result["retry_allowed"])

        def test_concurrent_states_preserve_delivery_and_failure(self):
            with self.open() as db:
                self.bind(db)
            self.race([lambda db, s=s: self.receipt(db, s)
                       for s in ("sent", "delivered", "read", "failed")])
            result = self.inspect()
            self.assertEqual(result["observed_states"], ["sent", "delivered", "read", "failed"])
            self.assertTrue(result["delivery_confirmed"])
            self.assertTrue(result["failure_observed"])
            self.assertFalse(result["retry_allowed"])

        def test_other_clinic_or_contact_cannot_confirm_bound_reply(self):
            with self.open() as db:
                self.bind(db)
                self.assertFalse(self.receipt(db, clinic_id="other")["correlated"])
                self.assertFalse(self.receipt(db, sender_digest="c" * 64)["correlated"])
            self.assertFalse(self.inspect()["delivery_confirmed"])

        def test_committed_orphan_reconciles_on_later_connection(self):
            with self.open() as db:
                self.assertFalse(self.receipt(db)["correlated"])
            with self.open() as db:
                self.assertTrue(self.bind(db)["delivery_confirmed"])
            self.assertTrue(self.inspect()["delivery_confirmed"])

    return unittest.defaultTestLoader.loadTestsFromTestCase(ReceiptPostgresTests)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lab-root", required=True)
    parser.add_argument("--opt-in", required=True)
    args = parser.parse_args(argv)
    root = validate_local_opt_in(args.lab_root, opt_in=args.opt_in,
                                 uid=os.geteuid(), env=os.environ)
    import psycopg
    database = LocalDatabase(root, psycopg.connect)
    with database.open():
        pass
    result = unittest.TextTestRunner(verbosity=2).run(real_suite(database))
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    raise SystemExit(main())
