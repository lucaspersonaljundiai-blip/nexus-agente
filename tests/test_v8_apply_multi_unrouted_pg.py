"""The worker-side migration runner: applies once, is idempotent, refuses any other SQL, leaves the receiver INSERT-only."""
import os
import tempfile
import unittest
from pathlib import Path

from scripts import v8_apply_multi_unrouted as m

DSN = os.environ.get('NEXUS_TEST_PG_DSN')


@unittest.skipUnless(DSN, 'NEXUS_TEST_PG_DSN required')
class ApplyPg(unittest.TestCase):
    def setUp(self):
        import psycopg
        self.psycopg = psycopg
        with psycopg.connect(DSN, autocommit=True) as c:
            c.execute('DROP TABLE IF EXISTS nexus_v7_test.v8_multi_unrouted_done')
            c.execute('DROP TABLE IF EXISTS nexus_v7_test.v8_multi_unrouted_inbox')
        self.connect = lambda: psycopg.connect(DSN, autocommit=False)
        self.logs = []

    def test_applies_then_rerun_is_a_noop_and_grants_are_insert_only(self):
        self.assertEqual(m.apply(self.connect, log=self.logs.append), 'APPLIED')
        self.assertEqual(m.apply(self.connect, log=self.logs.append), 'APPLIED')
        with self.psycopg.connect(DSN) as c:
            row = c.execute("SELECT has_table_privilege('nexus_v6_runtime','nexus_v7_test.v8_multi_unrouted_inbox','INSERT'),"
                            "has_table_privilege('nexus_v6_runtime','nexus_v7_test.v8_multi_unrouted_inbox','SELECT'),"
                            "has_table_privilege('nexus_v6_runtime','nexus_v7_test.v8_multi_unrouted_done','INSERT')").fetchone()
        self.assertEqual(row, (True, False, False))

    def test_any_other_sql_is_refused_and_nothing_is_created(self):
        with tempfile.TemporaryDirectory() as d:
            other = Path(d) / 'x.sql'
            other.write_text('CREATE TABLE nexus_v7_test.should_not_exist(a int);')
            self.assertEqual(m.apply(self.connect, path=other, log=self.logs.append), 'REFUSED_CONTENT')
        with self.psycopg.connect(DSN) as c:
            self.assertIsNone(c.execute("SELECT to_regclass('nexus_v7_test.should_not_exist')").fetchone()[0])

    def test_failure_is_a_status_with_class_and_sqlstate_only(self):
        def broken():
            raise self.psycopg.OperationalError('password=hunter2 host=secret')
        self.assertEqual(m.apply(broken, log=self.logs.append), 'FAILED')
        self.assertTrue(self.logs[0].startswith('V8_MIGRATION_FAILED_OperationalError'))
        self.assertNotIn('hunter2', ''.join(self.logs))

    def test_skipped_unless_flag_and_worker(self):
        self.assertEqual(m.maybe_apply({}), 'SKIPPED')
        self.assertEqual(m.maybe_apply({m.FLAG: m.FLAG_VALUE}), 'SKIPPED')


if __name__ == '__main__':
    unittest.main()
