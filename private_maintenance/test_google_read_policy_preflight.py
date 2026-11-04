"""Offline synthetic tests for Google READ private policy preflight.

Never connects to Render, PostgreSQL, Google, or an external service.
"""
import contextlib
import importlib.util
import io
from pathlib import Path
import json
import os
import sys
import types
import unittest
from unittest.mock import patch

SPEC = importlib.util.spec_from_file_location(
    "google_read_policy_preflight",
    Path(__file__).with_name("google_read_policy_preflight.py"),
)
preflight = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(preflight)
DSN = "password=SYNTHETIC_SECRET_DO_NOT_PRINT user=nexus_pilot_runtime_v1"

class Cursor:
    def __init__(self, row, fail=False):
        self.row, self.fail, self.statements = row, fail, []
    def __enter__(self):
        return self
    def __exit__(self, *args):
        return False
    def execute(self, sql):
        self.statements.append(sql)
        if self.fail:
            raise RuntimeError("SYNTHETIC_SECRET_DO_NOT_PRINT")
    def fetchone(self):
        return self.row

class Connection:
    def __init__(self, cursor):
        self._cursor = cursor
    def __enter__(self):
        return self
    def __exit__(self, *args):
        return False
    def cursor(self):
        return self._cursor

class PrivatePolicyPreflightTests(unittest.TestCase):
    def run_case(self, *, row=(True,)*5, dsn=DSN, role="nexus_pilot_runtime_v1",
                 malformed=False, no_driver=False, connection_error=False,
                 query_error=False):
        cursor = Cursor(row, fail=query_error)
        calls = []
        def connect(value, **kwargs):
            calls.append((value, kwargs))
            if connection_error:
                raise RuntimeError("SYNTHETIC_SECRET_DO_NOT_PRINT")
            return Connection(cursor)
        def conninfo(value):
            if malformed:
                raise ValueError("SYNTHETIC_SECRET_DO_NOT_PRINT")
            return {"user": role}
        pg = types.ModuleType("psycopg")
        pg.connect = connect
        info = types.ModuleType("psycopg.conninfo")
        info.conninfo_to_dict = conninfo
        pg.conninfo = info
        modules = {"psycopg": pg, "psycopg.conninfo": info}
        if no_driver:
            modules = {"psycopg": None, "psycopg.conninfo": None}
        out, err = io.StringIO(), io.StringIO()
        with patch.dict(sys.modules, modules), patch.dict(
            os.environ,
            {"NEXUS_GOOGLE_ENROLLMENT_POSTGRES_DSN": dsn} if dsn is not None else {},
            clear=True,
        ), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            exit_code = preflight.main()
        self.assertNotIn("SYNTHETIC_SECRET_DO_NOT_PRINT", out.getvalue()+err.getvalue())
        self.assertEqual(err.getvalue(), "")
        return exit_code, out.getvalue().strip(), cursor.statements, calls

    def test_all_true_and_sql_safety(self):
        code, out, statements, calls = self.run_case()
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out), dict.fromkeys(preflight.FIELDS, True))
        self.assertEqual(statements[0], "SET TRANSACTION READ ONLY")
        self.assertEqual(len(statements), 2)
        self.assertTrue(statements[1].strip().upper().startswith("SELECT"))
        for forbidden in ("INSERT ", "UPDATE ", "DELETE ", "ALTER "):
            self.assertNotIn(forbidden, statements[1].upper())
        kwargs = calls[0][1]
        self.assertEqual(kwargs["sslmode"], "require")
        self.assertEqual(kwargs["connect_timeout"], 5)
        for setting in ("default_transaction_read_only=on",
                        "statement_timeout=5000", "lock_timeout=2000"):
            self.assertIn(setting, kwargs["options"])

    def test_each_indicator_false(self):
        for pos, name in enumerate(preflight.FIELDS):
            with self.subTest(indicator=name):
                vals = [True] * 5
                vals[pos] = False
                code, out, _, _ = self.run_case(row=tuple(vals))
                self.assertEqual(code, 2)
                self.assertIs(json.loads(out)[name], False)

    def test_missing_dsn(self):
        self.assertEqual(self.run_case(dsn=None)[:2], (1, "BLOCKED: runtime_dsn_absent"))
    def test_missing_driver(self):
        self.assertEqual(self.run_case(no_driver=True)[:2], (1, "BLOCKED: driver_unavailable"))
    def test_wrong_role_no_connection(self):
        code, out, statements, calls = self.run_case(role="other_role")
        self.assertEqual((code, out), (1, "BLOCKED: runtime_principal_mismatch"))
        self.assertFalse(statements)
        self.assertFalse(calls)
    def test_malformed_dsn(self):
        self.assertEqual(self.run_case(malformed=True)[:2], (1, "BLOCKED: invalid_runtime_dsn"))
    def test_connection_exception(self):
        self.assertEqual(self.run_case(connection_error=True)[:2], (1, "BLOCKED: private_read_failed"))
    def test_sql_exception(self):
        self.assertEqual(self.run_case(query_error=True)[:2], (1, "BLOCKED: private_read_failed"))
    def test_empty_row(self):
        self.assertEqual(self.run_case(row=None)[:2], (1, "BLOCKED: private_read_failed"))
    def test_short_row(self):
        self.assertEqual(self.run_case(row=(True,)*4)[:2], (1, "BLOCKED: private_read_failed"))
    def test_non_boolean_result(self):
        self.assertEqual(self.run_case(row=(True, True, 1, True, True))[:2],
                         (1, "BLOCKED: private_read_failed"))

if __name__ == "__main__":
    unittest.main()
