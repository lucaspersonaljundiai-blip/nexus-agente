"""Fail-closed private database preflight, without network or secrets in test."""
from __future__ import annotations

import json
import logging
import sys
import types
import unittest
from unittest.mock import Mock, patch

from nexus_adaptacao.meta_config_startup_audit import (
    check_database_readonly, emit_database_once,
)


def _fake_psycopg(*, row=(True, False), fail=False, counts=()):
    driver = types.ModuleType("psycopg")
    cursor = Mock()
    if fail:
        cursor.execute.side_effect = RuntimeError("PASSWORD=NEVER-LOG-THIS")
    cursor.fetchone.return_value = row
    cursor.fetchall.return_value = counts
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
        fake, cur = _fake_psycopg(row=(True, False), counts=(("message", None, 2), ("status", "delivered", 1)))
        dsn = "postgresql://user:secret@private.host/nexus"
        with patch.dict(sys.modules, {"psycopg": fake}):
            result = check_database_readonly({
                "NEXUS_META_DB_PREFLIGHT": "1", "NEXUS_META_POSTGRES_DSN": dsn,
                "NEXUS_META_TEST_CLINIC_ID": "fixture-clinic"})
        fake.connect.assert_called_once_with(dsn, connect_timeout=3)
        sql = [a.args[0] for a in cur.execute.call_args_list]
        self.assertEqual(sql[:2], ["SET TRANSACTION READ ONLY",
                                   "SET LOCAL statement_timeout = 3000"])
        self.assertEqual(4,len(sql))
        self.assertIn("to_regclass", sql[2])
        self.assertTrue(sql[3].startswith("SELECT kind, delivery_state, COUNT(*) "))
        self.assertIn("WHERE clinic_id = %s",sql[3])
        self.assertIn("GROUP BY kind, delivery_state",sql[3])
        self.assertEqual(("fixture-clinic",),cur.execute.call_args_list[3].args[1])
        self.assertTrue(all(q.startswith(("SET ","SELECT ")) for q in sql))
        self.assertTrue(result["sandbox_status_audit_ok"])
        self.assertEqual(2,result["sandbox_test_inbound_rows"])
        self.assertEqual(1,result["sandbox_delivered_status_rows"])
        self.assertNotIn(dsn,json.dumps(result))
        self.assertNotIn("INSERT ", " ".join(sql))
        self.assertNotIn("CREATE ", " ".join(sql))
        self.assertEqual(result["database_connect_ok"], True)
        self.assertEqual(result["inbox_table_exists"], True)
        self.assertEqual(result["reply_claim_table_exists"], False)
        self.assertFalse(result["actual_meta_delivery_proven"])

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

    def test_missing_inbox_never_runs_aggregate_query(self):
        fake,cur=_fake_psycopg(row=(False,False))
        with patch.dict(sys.modules,{"psycopg":fake}):
            result=check_database_readonly({"NEXUS_META_DB_PREFLIGHT":"1",
                "NEXUS_META_POSTGRES_DSN":"postgresql://fixture@private/db"})
        self.assertEqual(3,cur.execute.call_count);cur.fetchall.assert_not_called()
        self.assertTrue(result["database_connect_ok"]);self.assertFalse(result["sandbox_status_audit_ok"])
        self.assertFalse(result["actual_meta_delivery_proven"])

    def test_aggregate_failure_cannot_claim_status_proof(self):
        fake,cur=_fake_psycopg();cur.fetchall.side_effect=RuntimeError("SECRET provider detail")
        with patch.dict(sys.modules,{"psycopg":fake}):
            result=check_database_readonly({"NEXUS_META_DB_PREFLIGHT":"1",
                "NEXUS_META_POSTGRES_DSN":"postgresql://fixture@private/db"})
        self.assertEqual(4,cur.execute.call_count)
        self.assertFalse(result["sandbox_status_audit_ok"]);self.assertFalse(result["actual_meta_delivery_proven"])
        self.assertNotIn("SECRET",json.dumps(result))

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
