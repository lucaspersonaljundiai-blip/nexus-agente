"""Offline SQLite adapter tests; not validation of this patch on PostgreSQL.

Actual application turn/rollback and independent connections are exercised.
PostgreSQL placeholders, FOR UPDATE and transaction modes are adapted here.
"""
from pathlib import Path
import sqlite3
import tempfile
import types
import unittest
from unittest.mock import patch

from nexus_adaptacao import family_pilot_pg_smoke as smoke


class Cursor:
    def __init__(self, connection):
        self.connection = connection
        self.raw = connection.db.cursor()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.raw.close()

    def execute(self, sql, params=()):
        self.connection.calls.append((sql, params))
        if sql.startswith("SET TRANSACTION"):
            self.connection.readonly = True
            self.connection.db.execute("PRAGMA query_only=ON")
            return
        if self.connection.fail_reads and sql.startswith("SELECT COUNT"):
            raise RuntimeError("fixture verification unavailable")
        sql = sql.replace("%s", "?").replace(" FOR UPDATE", "")
        sql = sql.replace("DEFAULT NOW()", "DEFAULT CURRENT_TIMESTAMP")
        return self.raw.execute(sql, params)

    @property
    def rowcount(self):
        return self.raw.rowcount

    def fetchone(self):
        return self.raw.fetchone()

    def fetchall(self):
        return self.raw.fetchall()


class Connection:
    def __init__(self, path):
        self.db = sqlite3.connect(path)
        self.calls = []
        self.readonly = False
        self.fail_reads = False
        self.fail_rollback = False
        self.closed = False

    def __enter__(self):
        return self

    def __exit__(self, kind, value, trace):
        try:
            self.db.rollback() if kind else self.db.commit()
        finally:
            self.close()

    def cursor(self):
        return Cursor(self)

    def rollback(self):
        self.db.rollback()
        if self.fail_rollback:
            raise RuntimeError("fixture rollback acknowledgement lost")

    def close(self):
        self.db.close()
        self.closed = True


class SmokeCleanupTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "fixture.sqlite"
        self.connections = []
        self.before_connect = lambda index: None
        def connect(dsn, **kwargs):
            self.assertEqual(dsn, "postgresql://synthetic-fixture")
            self.before_connect(len(self.connections))
            conn = Connection(self.path)
            self.connections.append(conn)
            return conn
        self.module = types.SimpleNamespace(connect=connect)
        self.patcher = patch.dict("sys.modules", {"psycopg": self.module})
        self.patcher.start()
        self.addCleanup(self.patcher.stop)

    def run_smoke(self):
        return smoke.run_postgres_family_smoke("postgresql://synthetic-fixture")

    def seed(self, table, clinic=None):
        clinic = clinic or smoke._SYNTHETIC_CLINIC
        values = {
            "nexus_family_pilot_contacts": ("clinic_id,role,contact_digest", (clinic, "PAI", "fixture")),
            "nexus_family_pilot_admin_events": ("clinic_id,message_digest,command_digest", (clinic, "event", "cmd")),
            "nexus_family_pilot_sessions": ("clinic_id,contact_digest,stage", (clinic, "fixture", "idle")),
            "nexus_family_pilot_bookings": ("clinic_id,slot_id,contact_digest,role,motive,visit_kind,exams", (clinic, "fixture", "fixture", "PAI", "fake", "fake", "nao")),
            "nexus_family_pilot_events": ("clinic_id,event_digest,sender_digest,reply_text", (clinic, "fixture", "fixture", "fake")),
        }
        columns, params = values[table]
        with sqlite3.connect(self.path) as db:
            db.execute("INSERT INTO " + table + " (" + columns + ") VALUES (" +
                       ",".join("?" for _ in params) + ")", params)

    def test_success_requires_fresh_readonly_observation_after_rollback(self):
        result = self.run_smoke()
        self.assertTrue(result["cleanup_verified"])
        self.assertEqual(result["durable_synthetic_rows"], 0)
        self.assertEqual(result["durable_synthetic_bookings"], 0)
        self.assertEqual(result["fictional_patients"], 4)
        self.assertEqual(len(self.connections), 4)
        self.assertTrue(all(conn.closed for conn in self.connections))
        for conn in (self.connections[1], self.connections[3]):
            self.assertTrue(conn.readonly)
            self.assertEqual(len(conn.calls), 6)
            for sql, params in conn.calls[1:]:
                self.assertTrue(sql.startswith("SELECT COUNT(*)"))
                self.assertEqual(params, (smoke._SYNTHETIC_CLINIC,))
                self.assertNotIn(smoke._SYNTHETIC_CLINIC, sql)

    def test_preexisting_rows_in_each_table_block_before_synthetic_writes(self):
        for table in smoke._SMOKE_TABLES:
            with self.subTest(table=table):
                self.connections.clear()
                self.before_connect = lambda index: self.seed(table) if index == 1 else None
                with self.assertRaisesRegex(RuntimeError, "namespace is not empty"):
                    self.run_smoke()
                self.assertEqual(len(self.connections), 2)
                with sqlite3.connect(self.path) as db:
                    self.assertEqual(db.execute("SELECT COUNT(*) FROM " + table).fetchone()[0], 1)
                    db.execute("DELETE FROM " + table)

    def test_committed_residue_after_rollback_cannot_report_success(self):
        self.before_connect = lambda index: self.seed("nexus_family_pilot_bookings") if index == 3 else None
        with self.assertRaisesRegex(RuntimeError, "cleanup not verified"):
            self.run_smoke()
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM nexus_family_pilot_bookings").fetchone()[0], 1)

    def test_unavailable_postcheck_propagates_instead_of_claiming_zero(self):
        real_connect = self.module.connect
        def connect(*args, **kwargs):
            conn = real_connect(*args, **kwargs)
            conn.fail_reads = len(self.connections) == 4
            return conn
        self.module.connect = connect
        with self.assertRaisesRegex(RuntimeError, "verification unavailable"):
            self.run_smoke()
        self.assertTrue(self.connections[-1].closed)

    def test_other_clinic_rows_are_preserved_and_not_counted_as_fixture(self):
        self.before_connect = lambda index: self.seed("nexus_family_pilot_bookings", "other-fixture-clinic") if index == 1 else None
        self.assertTrue(self.run_smoke()["cleanup_verified"])
        with sqlite3.connect(self.path) as db:
            self.assertEqual(db.execute("SELECT clinic_id FROM nexus_family_pilot_bookings").fetchall(),
                             [("other-fixture-clinic",)])

    def test_turn_failure_rolls_back_without_returning_cleanup_success(self):
        with patch.object(smoke, "_doctor_view", side_effect=RuntimeError("fixture turn failed")):
            with self.assertRaisesRegex(RuntimeError, "turn failed"):
                self.run_smoke()
        self.assertTrue(self.connections[2].closed)
        with sqlite3.connect(self.path) as db:
            for table in smoke._SMOKE_TABLES:
                self.assertEqual(db.execute("SELECT COUNT(*) FROM " + table).fetchone()[0], 0)

    def test_rollback_error_cannot_return_a_success_result(self):
        real_connect = self.module.connect
        def connect(*args, **kwargs):
            conn = real_connect(*args, **kwargs)
            conn.fail_rollback = len(self.connections) == 3
            return conn
        self.module.connect = connect
        with self.assertRaisesRegex(RuntimeError, "rollback acknowledgement lost"):
            self.run_smoke()
        self.assertTrue(self.connections[2].closed)


if __name__ == "__main__":
    unittest.main()
