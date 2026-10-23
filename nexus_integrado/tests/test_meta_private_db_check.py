"""Fail-closed private database preflight, without network or secrets in test."""
from __future__ import annotations

import json
import logging
import sys
import types
import unittest
from unittest.mock import Mock, call, patch

from nexus_adaptacao.meta_config_startup_audit import (
    check_database_readonly, emit_database_once,
)


SCHEMA_SQL = (
    "SELECT to_regclass('public.nexus_meta_sandbox_events') IS NOT NULL, "
    "to_regclass('public.nexus_meta_test_reply_attempts') IS NOT NULL"
)
AGGREGATE_SQL = (
    "SELECT kind, delivery_state, COUNT(*) FROM public.nexus_meta_sandbox_events "
    "WHERE clinic_id = %s AND kind IN ('message', 'status') "
    "GROUP BY kind, delivery_state"
)


def _fake_psycopg(*, row=(True, False), rows=(), fail=False, fail_aggregate=False):
    driver = types.ModuleType("psycopg")
    cursor = Mock()
    if fail:
        cursor.execute.side_effect = RuntimeError("PASSWORD=NEVER-LOG-THIS")
    elif fail_aggregate:
        def execute(sql, *args):
            if sql == AGGREGATE_SQL:
                raise RuntimeError("PASSWORD=NEVER-LOG-THIS")
        cursor.execute.side_effect = execute
    cursor.fetchone.return_value = row
    cursor.fetchall.return_value = rows
    cursor.__enter__ = Mock(return_value=cursor)
    cursor.__exit__ = Mock(return_value=False)
    connection = Mock()
    connection.cursor.return_value = cursor
    connection.__enter__ = Mock(return_value=connection)
    connection.__exit__ = Mock(return_value=False)
    driver.connect = Mock(return_value=connection)
    return driver, cursor


class PrivateDatabasePreflightTests(unittest.TestCase):
    def test_disabled_is_inert_even_with_url(self):
        fake, _ = _fake_psycopg()
        with patch.dict(sys.modules, {"psycopg": fake}):
            result = check_database_readonly({
                "NEXUS_META_POSTGRES_DSN": "postgresql://REDACTED:REDACTED@host/db"})
        self.assertFalse(result["database_probe_attempted"])
        fake.connect.assert_not_called()

    def test_enabled_without_url_is_inert(self):
        fake, _ = _fake_psycopg()
        with patch.dict(sys.modules, {"psycopg": fake}):
            result = check_database_readonly({"NEXUS_META_DB_PREFLIGHT": "1"})
        self.assertFalse(result["database_url_format_valid"])
        self.assertFalse(result["database_probe_attempted"])
        fake.connect.assert_not_called()

    def test_readonly_valid_connect_uses_no_database_writes(self):
        fake, cur = _fake_psycopg(row=(True, False), rows=(
            ("message", None, 2), ("status", "sent", 3),
            ("status", "delivered", 4), ("status", "read", 5),
            ("status", "failed", 6),
        ))
        dsn = "postgresql://user:secret@private.host/nexus"
        clinic = "clinic-offline-test"
        with patch.dict(sys.modules, {"psycopg": fake}):
            result = check_database_readonly({
                "NEXUS_META_DB_PREFLIGHT": "1", "NEXUS_META_POSTGRES_DSN": dsn,
                "NEXUS_META_TEST_CLINIC_ID": clinic})
        fake.connect.assert_called_once_with(dsn, connect_timeout=3)
        # Exact call list rejects extra SQL, DDL and writes, while requiring
        # READ ONLY and timeout before schema inspection and tenant aggregates.
        self.assertEqual(cur.execute.call_args_list, [
            call("SET TRANSACTION READ ONLY"),
            call("SET LOCAL statement_timeout = 3000"),
            call(SCHEMA_SQL), call(AGGREGATE_SQL, (clinic,)),
        ])
        cur.fetchone.assert_called_once_with()
        cur.fetchall.assert_called_once_with()
        self.assertTrue(result["database_connect_ok"])
        self.assertTrue(result["inbox_table_exists"])
        self.assertFalse(result["reply_claim_table_exists"])
        self.assertTrue(result["sandbox_status_audit_ok"])
        self.assertEqual([result[k] for k in (
            "sandbox_test_inbound_rows", "sandbox_sent_status_rows",
            "sandbox_delivered_status_rows", "sandbox_read_status_rows",
            "sandbox_failed_status_rows")], [2, 3, 4, 5, 6])
        self.assertFalse(result["actual_meta_delivery_proven"])
        connection = fake.connect.return_value
        connection.__exit__.assert_called_once_with(None, None, None)
        connection.commit.assert_not_called()
        self.assertNotIn(clinic, json.dumps(result))
        self.assertNotIn(dsn, json.dumps(result))

    def test_missing_inbox_skips_aggregate_read(self):
        fake, cur = _fake_psycopg(row=(False, True))
        with patch.dict(sys.modules, {"psycopg": fake}):
            result = check_database_readonly({
                "NEXUS_META_DB_PREFLIGHT": "1",
                "NEXUS_META_POSTGRES_DSN": "postgresql://fixture@host/db"})
        self.assertEqual(cur.execute.call_args_list, [
            call("SET TRANSACTION READ ONLY"),
            call("SET LOCAL statement_timeout = 3000"), call(SCHEMA_SQL),
        ])
        cur.fetchall.assert_not_called()
        self.assertTrue(result["database_connect_ok"])
        self.assertFalse(result["inbox_table_exists"])
        self.assertTrue(result["reply_claim_table_exists"])
        self.assertFalse(result["sandbox_status_audit_ok"])
        self.assertEqual(result["sandbox_test_inbound_rows"], 0)

    def test_empty_aggregate_is_success_without_delivery_claim(self):
        fake, cur = _fake_psycopg(row=(True, True), rows=())
        with patch.dict(sys.modules, {"psycopg": fake}):
            result = check_database_readonly({
                "NEXUS_META_DB_PREFLIGHT": "1",
                "NEXUS_META_POSTGRES_DSN": "postgresql://fixture@host/db"})
        self.assertTrue(result["sandbox_status_audit_ok"])
        self.assertFalse(result["actual_meta_delivery_proven"])
        self.assertTrue(all(value == 0 for key, value in result.items()
                            if key.endswith("_rows")))

    def test_aggregate_failure_exits_context_and_does_not_claim_audit_success(self):
        fake, cur = _fake_psycopg(fail_aggregate=True)
        logger = Mock(spec=logging.Logger)
        env = {"NEXUS_META_DB_PREFLIGHT": "1",
               "NEXUS_META_POSTGRES_DSN": "postgresql://fixture-secret@private.host/db",
               "NEXUS_META_TEST_CLINIC_ID": "private-clinic-fixture"}
        with patch.dict(sys.modules, {"psycopg": fake}):
            self.assertTrue(emit_database_once(env, logger))
        printed = logger.warning.call_args.args[1]
        result = json.loads(printed)
        # Connection/schema succeeded, but the aggregate audit did not.
        self.assertTrue(result["database_connect_ok"])
        self.assertFalse(result["sandbox_status_audit_ok"])
        self.assertFalse(result["actual_meta_delivery_proven"])
        self.assertTrue(all(value == 0 for key, value in result.items()
                            if key.endswith("_rows")))
        cur.fetchall.assert_not_called()
        # The real driver's context owns rollback. This mock assertion only
        # proves the exception is passed to it before the outer catch.
        connection = fake.connect.return_value
        self.assertIs(connection.__exit__.call_args.args[0], RuntimeError)
        connection.commit.assert_not_called()
        for secret in ("fixture-secret", "private.host", "private-clinic-fixture",
                       "NEVER-LOG-THIS"):
            self.assertNotIn(secret, printed)

    def test_failure_is_false_and_never_leaks_error_or_dsn(self):
        fake, _ = _fake_psycopg(fail=True)
        logger = Mock(spec=logging.Logger)
        dsn = "postgresql://secret-password@private.host/nexus"
        env = {"NEXUS_META_DB_PREFLIGHT": "1", "NEXUS_META_POSTGRES_DSN": dsn}
        with patch.dict(sys.modules, {"psycopg": fake}):
            self.assertTrue(emit_database_once(env, logger))
        template, printed = logger.warning.call_args.args
        self.assertEqual(template, "NEXUS_META_LAB_DB_PREFLIGHT %s")
        parsed = json.loads(printed)
        self.assertTrue(parsed["database_probe_attempted"])
        self.assertFalse(parsed["database_connect_ok"])
        self.assertNotIn("secret-password", printed)
        self.assertNotIn("NEVER-LOG-THIS", printed)
        self.assertNotIn("private.host", printed)

    def test_no_log_when_disabled(self):
        logger = Mock(spec=logging.Logger)
        self.assertFalse(emit_database_once({}, logger))
        logger.warning.assert_not_called()

    def test_bad_schema_read_must_not_fake_success(self):
        fake, _ = _fake_psycopg(row=None)
        with patch.dict(sys.modules, {"psycopg": fake}):
            result = check_database_readonly({
                "NEXUS_META_DB_PREFLIGHT": "1",
                "NEXUS_META_POSTGRES_DSN": "postgresql://user@host/db"})
        self.assertFalse(result["database_connect_ok"])
        self.assertFalse(result["inbox_table_exists"])


if __name__ == "__main__":
    unittest.main()
