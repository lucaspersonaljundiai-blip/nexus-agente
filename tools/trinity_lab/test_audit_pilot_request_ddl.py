"""Offline synthetic unit tests only; the NEXUS application is never imported."""
import importlib.util
import io
from pathlib import Path
from contextlib import redirect_stdout
import tempfile
import unittest

spec = importlib.util.spec_from_file_location("ddl_auditor", Path(__file__).with_name("audit_pilot_request_ddl.py"))
a = importlib.util.module_from_spec(spec)
spec.loader.exec_module(a)

E = '''_S = "CREATE TABLE IF NOT EXISTS s (id int)"
_B = "CREATE TABLE IF NOT EXISTS b (id int)"
_E = "CREATE TABLE IF NOT EXISTS e (id int)"
_M = "CREATE TABLE IF NOT EXISTS m (id int)"
def ingest_pilot_message(x):
    from .family_pilot_window import bootstrap, phase
    from .family_pilot_receipts import install_schema
    cur.execute(_S)
    cur.execute(_B)
    cur.execute(_E)
    cur.execute(_M)
    bootstrap(cur)
    install_schema(cur)
    phase(cur)
    cur.execute("SELECT role FROM contacts")
'''
W = '''_W = "CREATE TABLE IF NOT EXISTS w(id int)"
_A = "CREATE TABLE IF NOT EXISTS audit(id int)"
def bootstrap(cur):
    cur.execute(_W)
    cur.execute(_A)
def phase(cur):
    bootstrap(cur)
'''
R = '''_SCHEMA = ("CREATE TABLE IF NOT EXISTS ref(id int)", "CREATE TABLE IF NOT EXISTS receipt(id int)")
def install_schema(cur):
    for statement in _SCHEMA:
        cur.execute(statement)
'''


def check(engine=E, window=W, receipts=R):
    data = {k: text.encode() for k, text in dict(engine=engine, window=window, receipts=receipts).items()}
    return a.audit(data, {k: a.blob(b) for k, b in data.items()})


class AuditTests(unittest.TestCase):
    def test_eight_creation_statements_and_phase(self):
        x = check()
        self.assertEqual((x["state"], x["direct_request_ddl_sites"], x["downstream_phase_ddl_sites"]),
                         ("DDL_IN_REQUEST", 8, 2))
        self.assertFalse(x["runtime_or_e2e_proven"])

    def test_removed_schema_calls_still_flags_phase(self):
        e = E.replace('    cur.execute(_S)\n', '').replace('    cur.execute(_B)\n', '').replace('    cur.execute(_E)\n', '').replace('    cur.execute(_M)\n', '').replace('    bootstrap(cur)\n', '').replace('    install_schema(cur)\n', '')
        x = check(engine=e)
        self.assertEqual((x["state"], x["direct_request_ddl_sites"], x["downstream_phase_ddl_sites"]),
                         ("DDL_IN_REQUEST", 0, 2))

    def test_clean_inspected_calls_are_not_e2e(self):
        e = '''def ingest_pilot_message(x):\n    from .family_pilot_window import bootstrap\n    from .family_pilot_receipts import install_schema\n    cur.execute("SELECT 1")\n'''
        x = check(engine=e)
        self.assertEqual(x["state"], "CHECKED_PATHS_CLEAN")
        self.assertFalse(x["runtime_or_e2e_proven"])

    def test_dynamic_sql_fails_closed(self):
        e = E.replace('cur.execute(_S)', 'cur.execute(dynamic_sql())')
        self.assertGreater(check(engine=e)["unresolved"], 0)

    def test_bad_helper_source_inconclusive(self):
        e = '''def ingest_pilot_message(x):\n    from unknown import bootstrap\n    bootstrap(cur)\n'''
        self.assertEqual(check(engine=e)["state"], "INDETERMINATE")

    def test_hash_tampering_and_nonexecuting_ast(self):
        data = {k: text.encode() for k, text in dict(engine=E, window=W, receipts=R).items()}
        shas = {k: a.blob(b) for k, b in data.items()}
        data["engine"] += b'\nraise RuntimeError("this must not run")\n'
        with self.assertRaisesRegex(ValueError, "Git blob mismatch"):
            a.audit(data, shas)
        self.assertEqual(check(engine=data["engine"].decode())["state"], "DDL_IN_REQUEST")

    def test_phase_direct_ddl_not_mistaken_for_clean(self):
        e = """def ingest_pilot_message(x):
    from .family_pilot_window import phase
    phase(cur)
"""
        w = """def bootstrap(cur):
    cur.execute("SELECT 1")
def phase(cur):
    cur.execute("CREATE TABLE dangerous (id int)")
"""
        x = check(engine=e, window=w)
        self.assertEqual(x["state"], "DDL_IN_REQUEST")
        self.assertEqual(x["downstream_phase_ddl_sites"], 1)

    def test_phase_dynamic_sql_not_mistaken_for_clean(self):
        e = """def ingest_pilot_message(x):
    from .family_pilot_window import phase
    phase(cur)
"""
        w = """def bootstrap(cur):
    cur.execute("SELECT 1")
def phase(cur):
    cur.execute(dynamic_sql)
"""
        x = check(engine=e, window=w)
        self.assertEqual(x["state"], "INDETERMINATE")
        self.assertGreater(x["unresolved"], 0)

    def test_unsupported_sql_sink_fails_closed(self):
        e = """def ingest_pilot_message(x):
    cur.executemany("CREATE TABLE hidden (id int)", [])
    cur.executescript("CREATE TABLE also_hidden (id int)")
"""
        x = check(engine=e)
        self.assertEqual(x["state"], "INDETERMINATE")
        self.assertEqual(x["unresolved"], 2)

    def test_execute_without_sql_is_unresolved(self):
        e = """def ingest_pilot_message(x):
    cur.execute()
"""
        self.assertEqual(check(engine=e)["state"], "INDETERMINATE")

    def test_aliased_bootstrap_is_not_silently_clean(self):
        e = """def ingest_pilot_message(x):
    from .family_pilot_window import bootstrap as setup
    setup(cur)
"""
        x = check(engine=e)
        self.assertEqual(x["state"], "DDL_IN_REQUEST")
        self.assertEqual(x["breakdown"]["window_bootstrap"], 2)

    def test_unreached_phase_is_not_promoted_to_live_path(self):
        e = """def ingest_pilot_message(x):
    cur.execute("SELECT 1")
"""
        w = """def bootstrap(cur):
    cur.execute("SELECT 1")
def phase(cur):
    cur.execute("CREATE TABLE not_reached (id int)")
"""
        x = check(engine=e, window=w)
        self.assertEqual(x["state"], "CHECKED_PATHS_CLEAN")
        self.assertEqual(x["downstream_phase_ddl_sites"], 0)

    def test_phase_known_select_plus_optional_for_share(self):
        e = """def ingest_pilot_message(x):
    from .family_pilot_window import phase
    phase(cur)
"""
        w = """def bootstrap(cur):
    cur.execute("SELECT 1")
def phase(cur, lock=False):
    cur.execute("SELECT opens_at FROM windows" + (" FOR SHARE" if lock else ""))
"""
        x = check(engine=e, window=w)
        self.assertEqual((x["state"], x["unresolved"], x["downstream_phase_ddl_sites"]),
                         ("CHECKED_PATHS_CLEAN", 0, 0))
        self.assertFalse(x["runtime_or_e2e_proven"])

    def test_conditional_ddl_cannot_be_hidden_in_else(self):
        e = """def ingest_pilot_message(x):
    from .family_pilot_window import phase
    phase(cur)
"""
        w = """def bootstrap(cur):
    cur.execute("SELECT 1")
def phase(cur, lock=False):
    cur.execute("SELECT 1" if lock else "CREATE TABLE hidden (id int)")
"""
        x = check(engine=e, window=w)
        self.assertEqual((x["state"], x["downstream_phase_ddl_sites"]), ("DDL_IN_REQUEST", 1))

    def test_conditional_two_ddls_one_site(self):
        e = """def ingest_pilot_message(x):
    cur.execute("CREATE TABLE a (id int)" if x else "ALTER TABLE a ADD COLUMN b int")
"""
        x = check(engine=e)
        self.assertEqual((x["state"], x["breakdown"]["direct"]), ("DDL_IN_REQUEST", 1))

    def test_dynamic_concat_remains_indeterminate(self):
        e = """def ingest_pilot_message(x):
    from .family_pilot_window import phase
    phase(cur)
"""
        w = """def bootstrap(cur):
    cur.execute("SELECT 1")
def phase(cur, suffix):
    cur.execute("SELECT 1" + suffix)
"""
        self.assertEqual(check(engine=e, window=w)["state"], "INDETERMINATE")

    def test_multiple_statements_no_false_clean(self):
        e = """def ingest_pilot_message(x):
    cur.execute("SELECT 1" + ("; DROP TABLE unsafe" if x else ""))
"""
        self.assertEqual(check(engine=e)["state"], "INDETERMINATE")

    def test_sql_comment_no_false_clean(self):
        e = """def ingest_pilot_message(x):
    cur.execute("SELECT 1 /* suffix */")
"""
        self.assertEqual(check(engine=e)["state"], "INDETERMINATE")

    def test_fstring_remains_indeterminate(self):
        e = """def ingest_pilot_message(x):
    cur.execute(f"SELECT {x}")
"""
        self.assertEqual(check(engine=e)["state"], "INDETERMINATE")

    def test_combinatorial_conditions_over_limit_fail_closed(self):
        # Five nested conditional suffixes: 32 possible values, beyond 16.
        expr = '"SELECT 1"' + ''.join(' + (" FOR SHARE" if flag%d else "")' % i for i in range(5))
        e = 'def ingest_pilot_message(x):\n    cur.execute(' + expr + ')\n'
        self.assertEqual(check(engine=e)["state"], "INDETERMINATE")

    def test_cli_blocked_when_sha_wrong(self):
        with tempfile.TemporaryDirectory() as root:
            args = ["--source-root", root]
            for name, rel in a.FILES.items():
                path = Path(root) / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                data = dict(engine=E, window=W, receipts=R)[name].encode()
                path.write_bytes(data)
                args += ["--sha-" + name, a.blob(data)]
            with redirect_stdout(io.StringIO()):
                self.assertEqual(a.main(args), 2)
            args[-1] = "0" * 40
            with redirect_stdout(io.StringIO()):
                self.assertEqual(a.main(args), 3)


if __name__ == "__main__":
    unittest.main()
