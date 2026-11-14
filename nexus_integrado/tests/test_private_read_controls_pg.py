"""Socketless PostgreSQL 18 acceptance of the exact test-control DDL and ACLs."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'scripts'))
import prepare_test_read_controls as controls
try:
    import embedded_postgres
    BIN = Path(embedded_postgres.__file__).parent / 'pginstall' / 'bin'
except ImportError:
    BIN = None


@unittest.skipIf(BIN is None, 'Requires optional embedded-postgres test dependency')
class ControlsPostgresTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='nexus-controls-pg-')
        self.addCleanup(self.temp.cleanup)
        self.data = Path(self.temp.name) / 'data'
        result = subprocess.run([str(BIN/'initdb'), '-D', str(self.data),
            '--no-locale', '--encoding=UTF8'], capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.run_sql('CREATE ROLE nexus_inbox_teste LOGIN;\n'
                     'CREATE ROLE nexus_pilot_runtime_v1 NOLOGIN;\n'
                     'CREATE DATABASE nexus_whatsapp_inbox_teste OWNER nexus_inbox_teste;\n',
                     database='postgres')

    def run_sql(self, sql, *, database=controls.DATABASE):
        result = subprocess.run([str(BIN/'postgres'), '--single', '-D', str(self.data), database],
            input=sql, capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn('ERROR:', result.stderr)
        self.assertNotIn('FATAL:', result.stderr)
        return result.stdout

    def ddl(self, ending='COMMIT;'):
        return ('SET SESSION AUTHORIZATION nexus_inbox_teste;\nBEGIN;\n'
                + controls.DDL.replace('\n', ' ') + '\n'
                + controls.ACL.replace('\n', ' ') + '\n' + ending + '\n')

    def test_committed_schema_has_empty_controls_and_minimum_read_privileges(self):
        self.run_sql(self.ddl())
        self.run_sql("""DO $$ BEGIN
          IF (SELECT count(*) FROM nexus_pilot_refresh_v1.fences)<>0
             OR (SELECT count(*) FROM nexus_pilot_refresh_v1.operations)<>0 THEN RAISE EXCEPTION 'not empty'; END IF;
          IF NOT has_schema_privilege('nexus_pilot_runtime_v1','nexus_pilot_refresh_v1','USAGE')
             OR has_schema_privilege('nexus_pilot_runtime_v1','nexus_pilot_refresh_v1','CREATE')
             OR NOT has_column_privilege('nexus_pilot_runtime_v1','nexus_pilot_refresh_v1.fences','state','SELECT')
             OR NOT has_column_privilege('nexus_pilot_runtime_v1','nexus_pilot_refresh_v1.fences','group_id','SELECT')
             OR NOT has_column_privilege('nexus_pilot_runtime_v1','nexus_pilot_refresh_v1.operations','group_id','SELECT')
             OR has_table_privilege('nexus_pilot_runtime_v1','nexus_pilot_refresh_v1.fences','UPDATE')
             OR has_table_privilege('nexus_pilot_runtime_v1','nexus_pilot_refresh_v1.operations','DELETE')
          THEN RAISE EXCEPTION 'ACL mismatch'; END IF;
        END $$;""".replace('\n',' ')+'\n')
        output = self.run_sql("SET SESSION AUTHORIZATION nexus_pilot_runtime_v1;\n"
            "SELECT NOT EXISTS(SELECT 1 FROM nexus_pilot_refresh_v1.fences WHERE group_id=decode(repeat('01',32),'hex') AND state<>'CLOSED') AS read_query_ok;\n")
        self.assertIn('read_query_ok = "t"', output)

    def test_rollback_leaves_neither_schema_nor_history(self):
        self.run_sql(self.ddl('ROLLBACK;'))
        self.run_sql("""DO $$ BEGIN IF to_regnamespace('nexus_pilot_refresh_v1') IS NOT NULL
          OR to_regclass('public.nexus_family_pilot_window_history') IS NOT NULL
          THEN RAISE EXCEPTION 'rollback left objects'; END IF; END $$;""".replace('\n',' ')+'\n')

    def test_history_immutable_and_foreign_fence_rejected(self):
        self.run_sql(self.ddl())
        self.run_sql("""SET SESSION AUTHORIZATION nexus_inbox_teste;
INSERT INTO public.nexus_family_pilot_window_history VALUES('run','clinic',now(),now()+interval '300 seconds',300,now(),NULL,'actor','approval','synthetic',now());
""")
        self.run_sql("""DO $$ BEGIN
          BEGIN UPDATE public.nexus_family_pilot_window_history SET reason='changed';
            RAISE EXCEPTION USING ERRCODE='XX001',MESSAGE='mutation unexpectedly allowed';
          EXCEPTION WHEN raise_exception THEN NULL; END;
          BEGIN INSERT INTO nexus_pilot_refresh_v1.fences(group_id,clinic_id,run_id,generation,state,authority_until)
            VALUES(decode(repeat('01',32),'hex'),'foreign','run',1,'RUNNING',now()+interval '300 seconds');
            RAISE EXCEPTION USING ERRCODE='XX001',MESSAGE='foreign fence unexpectedly allowed';
          EXCEPTION WHEN foreign_key_violation THEN NULL; END;
        END $$;""".replace('\n',' ')+'\n')

    def test_runtime_cannot_delete_control_records(self):
        self.run_sql(self.ddl())
        self.run_sql("SET SESSION AUTHORIZATION nexus_pilot_runtime_v1;\n"+"""DO $$ BEGIN
          BEGIN DELETE FROM nexus_pilot_refresh_v1.fences;
            RAISE EXCEPTION USING ERRCODE='XX001',MESSAGE='fence write unexpectedly allowed';
          EXCEPTION WHEN insufficient_privilege THEN NULL; END;
          BEGIN DELETE FROM nexus_pilot_refresh_v1.operations;
            RAISE EXCEPTION USING ERRCODE='XX001',MESSAGE='operation write unexpectedly allowed';
          EXCEPTION WHEN insufficient_privilege THEN NULL; END;
        END $$;""".replace('\n',' ')+'\n')


if __name__ == '__main__':
    unittest.main()
