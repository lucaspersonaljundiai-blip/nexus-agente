import importlib.util
import json
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location("diag", Path(__file__).resolve().parents[1] / "scripts/inspect_test_policy_metadata.py")
diag = importlib.util.module_from_spec(spec)
spec.loader.exec_module(diag)


class Cursor:
    def __init__(self, responses):
        self.responses = iter(responses)
        self.queries = []

    def __enter__(self): return self
    def __exit__(self, *args): pass
    def execute(self, query, params=None): self.queries.append(query)
    def fetchone(self):
        value = next(self.responses)
        if isinstance(value, Exception): raise value
        return value


class Connection:
    def __init__(self, responses):
        self.cur = Cursor(responses)
        self.rolled_back = False
    def cursor(self): return self.cur
    def rollback(self): self.rolled_back = True


class SafetyTests(unittest.TestCase):
    def check_result(self, responses):
        con = Connection(responses)
        result = diag.inspect(con)
        self.assertTrue(con.rolled_back)
        self.assertFalse(result["read_performed"])
        self.assertTrue(all(q.startswith(("SELECT ", "SHOW ", "SET LOCAL ")) for q in con.cur.queries))
        return result, con.cur.queries

    def test_writable_or_wrong_identity_never_queries_policy(self):
        for responses in [[("off",)], [("on",), (True, False)]]:
            result, queries = self.check_result(responses)
            self.assertEqual(result["status"], "NOT_VERIFIED")
            self.assertFalse(any("to_regclass" in q for q in queries))

    def test_missing_table_and_denied_acl_are_distinct(self):
        for tail, expected in [([(False,)], "POLICY_TABLE_MISSING"),
                               ([(True,), (False,)], "POLICY_SCHEMA_USAGE_DENIED"),
                               ([(True,), (True,), (False,)], "POLICY_SELECT_DENIED")]:
            result, _ = self.check_result([("on",), (True, True)] + tail)
            self.assertEqual(result["status"], expected)

    def test_aggregate_does_not_claim_exact_binding_or_decryption(self):
        result, queries = self.check_result([("on",), (True, True), (True,), (True,)] + [(True,)] * len(diag.COLUMNS) + [(True, False, True, True, False, False, False, False, False), (False, False, True), (False, True, True, True), (True, True), (True, False), (True, True, True, 5)])
        self.assertEqual(result["status"], "POLICY_METADATA_READ")
        self.assertFalse(result["binding_verified"])
        self.assertFalse(result["decryption_verified"])
        self.assertTrue(result["any_enabled_flags"])
        self.assertFalse(result["any_unexpired_policy"])
        self.assertFalse(result["latest_login_claimed"])
        self.assertFalse(result["latest_login_completed"])
        self.assertTrue(result["latest_login_unexpired"])
        self.assertFalse(result["principal_row_lock_privilege"])
        self.assertTrue(result["calendar_credential_present"])
        self.assertTrue(result["calendar_enrollment_lock_present"])
        self.assertTrue(result["operator_session_present"])
        self.assertFalse(result["any_unexpired_operator_session"])
        self.assertNotIn("ciphertext", queries[-1])
        self.assertNotIn("binding_hash", queries[-1])
        self.assertTrue(result["v6_schema_present"])
        self.assertTrue(result["v6_runtime_role_present"])
        self.assertTrue(result["v6_runtime_login_enabled"])
        self.assertEqual(result["v6_physical_table_count"], 5)
        self.assertFalse(result["v6_runtime_authentication_verified"])
        self.assertFalse(result["v6_ready_for_booking"])
        self.assertTrue(all("FROM nexus_v6_test." not in q for q in queries))

    def test_v6_catalog_missing_is_not_claimed_ready(self):
        prefix = [("on",), (True, True), (True,), (True,)]
        grants = [(True,)] * len(diag.COLUMNS)
        info = [(True, False, True, True, False, False, False, False, False),
                (False, False, True), (False, True, True, True),
                (True, True), (True, False)]
        result, queries = self.check_result(prefix + grants + info +
                                             [(False, False, False, 0)])
        self.assertEqual(result["status"], "POLICY_METADATA_READ")
        self.assertFalse(result["v6_schema_present"])
        self.assertFalse(result["v6_runtime_role_present"])
        self.assertFalse(result["v6_runtime_login_enabled"])
        self.assertEqual(result["v6_physical_table_count"], 0)
        self.assertFalse(result["v6_ready_for_booking"])
        self.assertTrue(any("pg_catalog.pg_roles" in q for q in queries))

    def test_v6_catalog_error_fails_closed_without_exposure(self):
        prefix = [("on",), (True, True), (True,), (True,)]
        grants = [(True,)] * len(diag.COLUMNS)
        info = [(True, False, True, True, False, False, False, False, False),
                (False, False, True), (False, True, True, True),
                (True, True), (True, False)]
        marker = "PRIVATE_V6_PASSWORD_CANNOT_LEAK"
        result, _ = self.check_result(prefix + grants + info +
                                      [RuntimeError(marker)])
        self.assertEqual(result["status"], "NOT_VERIFIED")
        self.assertEqual(result["stage"], "v6_catalog_only")
        self.assertNotIn(marker, json.dumps(result))

    def test_driver_secret_never_leaves_error(self):
        marker = "SYNTHETIC_PASSWORD_MUST_NOT_LEAVE"
        result, _ = self.check_result([("on",), (True, True), RuntimeError(marker)])
        self.assertNotIn(marker, json.dumps(result))
        self.assertEqual(result["stage"], "schema_lookup")


if __name__ == "__main__": unittest.main()
