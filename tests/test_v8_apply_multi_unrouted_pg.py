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
            self.assertEqual(c.execute('SELECT current_database()').fetchone(), ('v7_disposable',))
            c.execute('DROP TABLE IF EXISTS nexus_v7_test.v8_multi_unrouted_receipts')
            c.execute('DROP TABLE IF EXISTS nexus_v7_test.v8_multi_unrouted_recovery')
            c.execute('DROP TABLE IF EXISTS nexus_v7_test.v8_multi_unrouted_done')
            c.execute('DROP TABLE IF EXISTS nexus_v7_test.v8_multi_unrouted_inbox')
        # the disposable database carries older solo-briefing grants the production ACL does not have; remove them so
        # the receiver's exact-ACL gate (re-run by the migration before COMMIT) sees the production baseline
        self.solo = {}
        with psycopg.connect(DSN, autocommit=True) as c:
            for tbl in ('solo_briefing_deliveries', 'solo_briefings'):
                if c.execute('SELECT to_regclass(%s)', ('nexus_v7_test.' + tbl,)).fetchone()[0] is None:
                    continue
                grants = c.execute("SELECT privilege_type,is_grantable FROM information_schema.role_table_grants "
                                   "WHERE table_schema='nexus_v7_test' AND table_name=%s "
                                   "AND grantee='nexus_v6_runtime'", (tbl,)).fetchall()
                self.solo[tbl] = grants
                c.execute('REVOKE ALL ON nexus_v7_test.%s FROM nexus_v6_runtime' % tbl)
        self.connect = lambda: psycopg.connect(DSN, autocommit=False)
        self.logs = []

    def tearDown(self):
        with self.psycopg.connect(DSN, autocommit=True) as c:
            for tbl, grants in self.solo.items():
                for privilege, grantable in grants:
                    self.assertIn(privilege, ('SELECT','INSERT','UPDATE','DELETE','TRUNCATE','REFERENCES','TRIGGER'))
                    c.execute('GRANT %s ON nexus_v7_test.%s TO nexus_v6_runtime%s' %
                              (privilege, tbl, ' WITH GRANT OPTION' if grantable == 'YES' else ''))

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

    def test_rolls_back_when_the_receiver_gate_would_refuse_the_resulting_acl(self):
        with self.psycopg.connect(DSN, autocommit=True) as c:
            c.execute('GRANT UPDATE ON nexus_v7_test.v8_intake_outbox TO nexus_v6_runtime')
        try:
            self.assertEqual(m.apply(self.connect, log=self.logs.append), 'GRANTS_UNEXPECTED')
        finally:
            with self.psycopg.connect(DSN, autocommit=True) as c:
                c.execute('REVOKE UPDATE ON nexus_v7_test.v8_intake_outbox FROM nexus_v6_runtime')
        with self.psycopg.connect(DSN) as c:
            self.assertIsNone(c.execute("SELECT to_regclass('nexus_v7_test.v8_multi_unrouted_inbox')").fetchone()[0])

    def test_statements_never_contain_transaction_control(self):
        text = m._statements(m.MIGRATION.read_bytes()).upper()
        self.assertNotIn('BEGIN;', [line.strip() for line in text.splitlines()])
        self.assertNotIn('COMMIT;', [line.strip() for line in text.splitlines()])

    def test_skipped_unless_flag_and_worker(self):
        self.assertEqual(m.maybe_apply({}), 'SKIPPED')
        self.assertEqual(m.maybe_apply({m.FLAG: m.FLAG_VALUE}), 'SKIPPED')


if __name__ == '__main__':
    unittest.main()
