"""Offline SQL-contract tests, NOT PostgreSQL lock/concurrency evidence."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import re
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from nexus_adaptacao import family_pilot_pg as pilot
from nexus_adaptacao import family_pilot_window as window
from nexus_adaptacao import family_pilot_receipts as receipts
from nexus_adaptacao import family_pilot_migration as migration
from nexus_adaptacao import family_pilot_send_once as sender
from nexus_adaptacao.family_pilot_schema import PilotSchemaUnavailable
from test_family_pilot_pg import offline_service_connection, event, PHONE

DDL = re.compile(r"^\s*(CREATE|ALTER|DROP|TRUNCATE|GRANT|REVOKE)\b", re.I)
NOW = datetime(2026, 10, 25, tzinfo=timezone.utc)


class MissingSchema(Exception):
    def __init__(self, state):
        self.sqlstate = state


class Cursor:
    def __init__(self, fail_on=None, error=None):
        self.calls = []
        self.result = None
        self.fail_on = fail_on
        self.error = error
    def __enter__(self):
        return self
    def __exit__(self, *args):
        return False
    def execute(self, sql, args=()):
        self.calls.append(sql)
        if DDL.match(sql):
            raise AssertionError("Runtime attempted DDL")
        if self.fail_on and self.fail_on in sql:
            raise self.error
        if "SELECT role,consent_confirmed" in sql:
            self.result = ("PAI", True)
        elif "SELECT reply_text" in sql:
            self.result = None
        elif "SELECT opens_at,closes_at" in sql:
            self.result = (NOW - timedelta(minutes=1), NOW + timedelta(minutes=4))
        elif sql == "SELECT CLOCK_TIMESTAMP()":
            self.result = (NOW,)
        elif "SELECT stage,motive" in sql:
            self.result = ("idle", None, None, None, None, None, None)
        else:
            self.result = None
    def fetchone(self):
        return self.result
    def fetchall(self):
        return []


class Connection:
    def __init__(self, cursor):
        self.cur = cursor
        self.committed = self.rolled_back = False
    def cursor(self):
        return self.cur
    def __enter__(self):
        return self
    def __exit__(self, kind, value, tb):
        self.committed = kind is None
        self.rolled_back = kind is not None
        return False


def ingest(i=0):
    return pilot.ingest_pilot_message(
        event(sender_id=f"551199990000{i}", identity=f"wamid.synthetic{i}"),
        clinic_id="offline-clinic", digest_key=b"synthetic-only-key-1234567890123456",
        test_phone_number_id=PHONE, dsn="postgresql://unused-offline",
        offer_ttl_seconds=300)


class NoRuntimeDDLTests(unittest.TestCase):
    def test_four_simultaneous_entries_zero_ddl(self):
        barrier = threading.Barrier(4)
        connections = []
        guard = threading.Lock()
        def connect(*args, **kwargs):
            conn = Connection(Cursor())
            with guard:
                connections.append(conn)
            barrier.wait(timeout=5)
            return conn
        with offline_service_connection(connect):
            with ThreadPoolExecutor(max_workers=4) as pool:
                results = list(pool.map(ingest, range(4)))
        self.assertEqual(len(connections), 4)
        self.assertTrue(all(c.committed and not c.rolled_back for c in connections))
        self.assertTrue(all(r["ack_authorized"] and r["new"] for r in results))
        self.assertTrue(all("BEM-VINDO" in r["reply"] for r in results))
        self.assertFalse(any(DDL.match(sql) for c in connections for sql in c.cur.calls))

    def test_missing_table_and_column_roll_back_without_ack(self):
        for state, fragment in (("42P01", "CROSS JOIN nexus_family_reply_refs"),
                                ("42P01", "CROSS JOIN nexus_family_pilot_window"),
                                ("42703", "s.offer_snapshot"),
                                ("42P01", "SELECT role,consent_confirmed"),
                                ("42703", "SELECT stage,motive")):
            with self.subTest(state=state):
                conn = Connection(Cursor(fragment, MissingSchema(state)))
                with offline_service_connection(lambda *a, **k: conn):
                    with self.assertRaises(PilotSchemaUnavailable):
                        ingest()
                self.assertTrue(conn.rolled_back)
                self.assertFalse(conn.committed)
                self.assertFalse(any("INSERT INTO nexus_family_pilot_events" in s for s in conn.cur.calls))

    def test_duplicate_missing_ledger_fails_before_dedup(self):
        class DuplicateCursor(Cursor):
            def execute(self, sql, args=()):
                super().execute(sql, args)
                if "SELECT reply_text" in sql:
                    self.result = ("previous reply",)
        conn = Connection(DuplicateCursor("CROSS JOIN nexus_family_reply_receipts",
                                          MissingSchema("42P01")))
        with offline_service_connection(lambda *a, **k: conn):
            with self.assertRaises(PilotSchemaUnavailable):
                ingest()
        self.assertTrue(conn.rolled_back)
        self.assertFalse(any("SELECT reply_text" in s for s in conn.cur.calls))

    def test_invalid_request_never_checks_schema_or_connects(self):
        with offline_service_connection(
                lambda *a, **k: self.fail("Invalid request connected")):
            with self.assertRaises(ValueError):
                pilot.ingest_pilot_message(
                    b"invalid-json", clinic_id="offline", digest_key=b"x"*32,
                    test_phone_number_id=PHONE, dsn="postgresql://unused-offline")

    def test_unrelated_database_error_not_hidden(self):
        error = RuntimeError("connection lost")
        conn = Connection(Cursor("SELECT role,consent_confirmed", error))
        with offline_service_connection(lambda *a, **k: conn):
            with self.assertRaises(RuntimeError) as caught:
                ingest()
        self.assertIs(caught.exception, error)
        self.assertTrue(conn.rolled_back)

    def test_phase_never_bootstraps_and_missing_table_is_not_unscheduled(self):
        self.assertEqual(window.phase(Cursor(), "offline-clinic", lock=True), "open")
        with self.assertRaises(PilotSchemaUnavailable):
            window.phase(Cursor("SELECT opens_at", MissingSchema("42P01")), "offline-clinic")

    def test_receipt_missing_table_and_readonly_preflight(self):
        cur = Cursor()
        # A foreign tenant must never be allowed through the restricted
        # receipts preflight. The read-only relation checks run first.
        with self.assertRaises(PermissionError):
            receipts.require_schema(cur, clinic_id="offline-clinic")
        self.assertEqual(len(cur.calls), 2)
        self.assertTrue(all(s.startswith("SELECT ") for s in cur.calls))
        with self.assertRaises(PilotSchemaUnavailable):
            receipts.record_verified_receipt(
                Cursor("INSERT INTO nexus_family_reply_receipts", MissingSchema("42P01")),
                provider_state="delivered", clinic_id="offline-clinic", phone_id=PHONE,
                sender_digest="a"*64, provider_id="wamid.synthetic",
                digest_key=b"synthetic-only-key-1234567890123456")

    def test_restricted_receipt_privileges_fail_closed_without_mock(self):
        # Exercise the real authorization predicate independently from the
        # SQLite sender fixtures; this is not proof of PostgreSQL grants.
        class PrivilegeCursor:
            def __init__(self, row):
                self.row = row
                self.calls = []
            def execute(self, sql, args=()):
                self.calls.append((sql, args))
            def fetchone(self):
                return self.row

        for tenant in ("offline-clinic", "", None):
            with self.subTest(tenant=tenant):
                cur = PrivilegeCursor((True,))
                with self.assertRaises(PermissionError):
                    receipts.require_reply_privileges(cur, clinic_id=tenant)
                self.assertEqual(cur.calls, [])

        for row in ((False,), (None,), None, (), (1,), (True, False)):
            with self.subTest(row=row):
                cur = PrivilegeCursor(row)
                with self.assertRaises(PermissionError):
                    receipts.require_reply_privileges(cur, clinic_id="nexus-piloto")
                self.assertEqual(len(cur.calls), 1)
                self.assertIn("current_user='nexus_pilot_runtime_v1'", cur.calls[0][0])
                self.assertIn("has_column_privilege", cur.calls[0][0])
                self.assertTrue(cur.calls[0][0].lstrip().startswith("SELECT "))

        cur = PrivilegeCursor((True,))
        receipts.require_reply_privileges(cur, clinic_id="nexus-piloto")
        self.assertEqual(len(cur.calls), 1)
        self.assertTrue(cur.calls[0][0].lstrip().startswith("SELECT "))
        self.assertFalse(any(DDL.match(sql) for sql, _ in cur.calls))

    def test_sender_missing_ledger_rolls_back_before_transport(self):
        env = {
            "NEXUS_META_FAMILY_PILOT_ENABLED": "1",
            "NEXUS_META_FAMILY_PILOT_SEND_ENABLED": "1",
            "NEXUS_META_FAMILY_SEND_APPROVED": "1",
            "NEXUS_FAMILY_SEND_ALLOWED_ROLE": "PAI",
            "NEXUS_META_TEST_PHONE_NUMBER_ID": PHONE,
            "NEXUS_META_EVENT_DIGEST_KEY": "synthetic-key-not-a-secret-" * 2,
            "NEXUS_META_ACCESS_TOKEN": "synthetic-token-not-a-secret-" * 2,
            "NEXUS_META_GRAPH_VERSION": "v23.0",
            "NEXUS_META_POSTGRES_DSN": "postgresql://unused-offline",
        }
        conn = Connection(Cursor("FROM nexus_family_reply_refs", MissingSchema("42P01")))
        with offline_service_connection(lambda *a, **k: conn):
            with patch.object(sender.urllib.request, "build_opener") as transport:
                with self.assertRaises(PilotSchemaUnavailable):
                    sender.send_prepared_reply_once(
                        env, clinic_id="offline-clinic", sender="5511999900000",
                        event_digest="a"*64)
                transport.assert_not_called()
        self.assertTrue(conn.rolled_back)
        self.assertFalse(any(s.startswith("UPDATE ") for s in conn.cur.calls))

    def test_explicit_migration_contains_all_ddl_and_is_repeatable(self):
        # Captures SQL only: actual PG migration/idempotency still needs isolated PG.
        cur = SimpleNamespace(calls=[])
        cur.execute = cur.calls.append
        migration.install_schema(cur)
        first = list(cur.calls)
        migration.install_schema(cur)
        self.assertEqual(cur.calls, first * 2)
        self.assertEqual(len(first), 10)
        self.assertEqual(sum(s.startswith("CREATE TABLE IF NOT EXISTS") for s in first), 8)
        self.assertEqual(sum("ADD COLUMN IF NOT EXISTS" in s for s in first), 2)


if __name__ == "__main__":
    unittest.main()
