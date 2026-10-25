import contextlib
import io
import unittest
from unittest.mock import patch
import verify_first_change_pg as m

class GuardTests(unittest.TestCase):
    def setUp(self):
        self.env=dict(NEXUS_LAB_PG_ACK='disposable-local-rollback-only',NEXUS_LAB_PG_HOST='127.0.0.1',
            NEXUS_LAB_PG_DATABASE='nexus_lab_changes',NEXUS_LAB_PG_USER='lab',NEXUS_LAB_PG_PORT='5432')
    def test_explicit_local_target_pins_hostaddr(self):
        s=m.settings(self.env);self.assertEqual('127.0.0.1',s['hostaddr']);self.assertEqual(5432,s['port'])
    def test_missing_required_values_fail(self):
        for key in self.env:
            with self.subTest(key=key),self.assertRaises(ValueError):m.settings({k:v for k,v in self.env.items() if k!=key})
    def test_remote_and_ambiguous_hosts_refused(self):
        for host in ('localhost','::1','render.com','127.0.0.1,render.com','/tmp'):
            with self.assertRaises(ValueError):m.settings(self.env|{'NEXUS_LAB_PG_HOST':host})
    def test_nondisposable_database_and_invalid_port_refused(self):
        for name in ('postgres','nexus','nexus_lab_','nexus_lab_x;DROP'):
            with self.assertRaises(ValueError):m.settings(self.env|{'NEXUS_LAB_PG_DATABASE':name})
        for port in ('0','65536','-1','abc'):
            with self.assertRaises(ValueError):m.settings(self.env|{'NEXUS_LAB_PG_PORT':port})
    def test_schema_extracted_without_executing_module(self):
        self.assertEqual('CREATE TABLE x(a int);',m.ddl("raise RuntimeError()\nSCHEMA_SQL='CREATE TABLE x(a int);'"))
    def test_actual_migration_strips_only_outer_control(self):
        body=m.migration((m.ROOT/'nexus_integrado/sql/morpheus_changes_occupancy_v2.sql').read_text())
        self.assertIn('ALTER TABLE',body);self.assertNotIn('COMMIT',body)
        for text in ('SELECT 1;','BEGIN;\nCOMMIT;\nCOMMIT;','BEGIN;\nROLLBACK;\nCOMMIT;'):
            with self.assertRaises(ValueError):m.migration(text)
    def test_missing_ack_exits_sanitized_without_importing_driver(self):
        stream=io.StringIO()
        with patch.dict(m.os.environ,{'SECRET':'never-print-this'},clear=True),contextlib.redirect_stderr(stream):
            self.assertEqual(1,m.main())
        self.assertEqual('{"passed": false, "error_type": "ValueError"}\n',stream.getvalue())

if __name__=='__main__':unittest.main()
