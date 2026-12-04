"""Native migration transaction gate: synthetic catalogs, no server or DSN I/O."""
import hashlib
import json
from pathlib import Path
import re
import tempfile
import unittest
from unittest.mock import Mock, patch

from scripts import v8_apply_native_workflows as runner
from tests import test_v8_apply_intake_mode as mode
from tests.test_v8_resume_connection_permissions import (
    LEGACY_GRANTS, RESUME_GRANTS, SESSION_GRANTS, INTAKE_GRANTS, AUDIO_GRANTS,
)


ENV = dict(mode.ENV, **{flag:'NO' for flag in runner.OFF_FLAGS})
BASE_GRANTS = LEGACY_GRANTS | RESUME_GRANTS | SESSION_GRANTS | INTAKE_GRANTS | AUDIO_GRANTS


class Database(mode.Database):
    def __init__(self, **faults):
        super().__init__(**faults)
        # The earlier mode migration is already installed. Native DDL is tracked
        # separately so inherited catalog fixtures describe that fixed baseline.
        self.after = True
        self.native_count = 0
        self.incremental = bool(faults.get('incremental'))
        self.bodies = ({runner.INCREMENTAL_FILE: runner.incremental_body()} if self.incremental
                       else runner.migration_bodies())

    def cursor(self):
        return Cursor(self)


class Cursor(mode.Cursor):
    def execute(self, sql, params=None):
        db = self.db
        if '/* v8-mode:' in sql:
            return super().execute(sql, params)
        db.queries.append((sql, params))
        self.rows = []
        if sql.startswith(('SET ', 'LOCK TABLE ')):
            if sql.startswith('LOCK ') and db.faults.get('lock_error'):
                raise RuntimeError('synthetic-secret must never be logged')
            return
        if sql in db.bodies.values():
            db.native_count += 1
            if db.faults.get('ddl_error') == db.native_count:
                raise RuntimeError('synthetic-secret must never be logged')
            return
        match = re.search(r'/\* v8-native:([^*]+) \*/', sql)
        if match is None:
            raise AssertionError('Unexpected unmarked statement')
        marker = match.group(1)
        after = db.native_count == len(db.bodies)
        baseline = db.incremental and not after
        if marker == 'identity':
            self.rows = [(db.faults.get('database', db.database), runner.OWNER, runner.OWNER,
                          'off' if db.apply else 'on', True)]
        elif marker == 'objects':
            names = list(runner.NEW_TABLES+runner.NEW_VIEWS) if after else (
                list(runner.BASE_NATIVE_TABLES+runner.NEW_VIEWS) if baseline else [])
            if db.faults.get('already_applied'):
                names = list(runner.NEW_TABLES+runner.NEW_VIEWS)
            if db.faults.get('partial_object') and not after:
                names = [runner.NEW_TABLES[0]]
            self.rows = [(name, 'v' if name in runner.NEW_VIEWS else 'r', runner.OWNER, runner.OWNER,
                (['security_barrier=true'] if not db.faults.get('view_barrier') else None)
                    if name in runner.NEW_VIEWS else None, False, False) for name in names]
        elif marker == 'functions':
            functions = runner.function_hashes(runner.migration_bodies()) if after or baseline or db.faults.get('orphan_function') else {}
            if baseline:
                functions = {name: sha for name, sha in functions.items() if name not in runner.FUNCTION_SETTINGS}
            self.rows = [(name, 0, *runner.FUNCTION_SETTINGS.get(name, (False, None)), runner.OWNER,
                '0'*64 if after and db.faults.get('new_function') else sha) for name, sha in functions.items()]
        elif marker == 'triggers':
            self.rows = [(table,name,fn,kind,'O',True,0,'nexus_v7_test')
                for (table,name),(fn,kind) in runner.NEW_TRIGGERS.items()
                 if not baseline or (table in runner.BASE_NATIVE_TABLES and fn not in runner.FUNCTION_SETTINGS)]
            if db.faults.get('new_trigger'):
                self.rows.pop()
        elif marker == 'foreign-keys':
            self.rows = [(a,list(b),c,list(d),e,f,True,'nexus_v7_test','a','a')
                         for a,b,c,d,e,f in sorted(runner.FK_TARGETS)
                         if not baseline or a in runner.BASE_NATIVE_TABLES]
            if db.faults.get('foreign_key'):
                a,b,_,d,e,f,*tail = self.rows[0]
                self.rows[0] = (a,b,'conversations',d,e,f,*tail)
        elif marker == 'pending-index':
            self.rows = [(True,True,True,
                'old_table' if db.faults.get('pending_index_owner') else 'v8_change_operations',
                ['change_id'] if db.faults.get('pending_index_columns') else ['session_id'],
                "phase <> ALL (ARRAY['APPLIED'::text,'REJECTED'::text,'CONFLICT'::text,'EXPIRED'::text,'ABORTED'::text])"
                + (' OR TRUE' if db.faults.get('pending_index') else ''))]
        elif marker == 'legacy-columns':
            self.rows = [('released_at','timestamp with time zone',False),
                         ('release_change_id','text',False)] if after else []
            if after and db.faults.get('legacy_columns'):
                self.rows.pop()
        elif marker == 'legacy-unique':
            self.rows = [] if after else [('u',True,True,True,True,True,['clinic_id','calendar_id','slot_id'])]
            if not after and db.faults.get('legacy_unique'):
                self.rows = []
        elif marker == 'occupancy-index':
            self.rows = [(True,True,True,True,True,3,3,True,True,['clinic_id','calendar_id','slot_id'],
                          'released_at IS NULL' if not db.faults.get('occupancy_index') else 'released_at IS NOT NULL')] if after else []
        elif marker == 'release-check':
            self.rows = [('c',True,"CHECK ((released_at IS NULL AND release_change_id IS NULL) OR "
                          "(released_at IS NOT NULL AND release_change_id IS NOT NULL AND state='CONFIRMED'))")] if after else []
            if after and db.faults.get('release_check'):
                self.rows = []
        elif marker == 'legacy-fingerprint':
            self.rows = [(2,'0'*64 if after and db.faults.get('legacy_changed') else 'a'*64,
                          int(after and bool(db.faults.get('legacy_released'))))]
        elif marker.startswith('fingerprint:'):
            table = marker.split(':')[1]
            sha = hashlib.sha256(table.encode()).hexdigest()
            if after and db.faults.get('changed_table') == table:
                sha = '0'*64
            self.rows = [(2,sha)]
        elif marker == 'grants':
            grants = BASE_GRANTS | (runner.NEW_GRANTS if after or baseline else set())
            if db.faults.get('missing_base_grant'):
                grants = grants - {('v8_session_inbox','INSERT')}
            if after and db.faults.get('extra_grant'):
                grants = grants | {('v8_change_operations','INSERT')}
            self.rows = list(grants)
        elif marker == 'new-counts':
            self.rows = [(name, int(name == db.faults.get('new_row'))) for name in (runner.INCREMENTAL_TABLES if db.incremental else runner.NEW_TABLES)]
        elif marker in ('private-acl','private-functions'):
            self.rows = [(int(bool(db.faults.get(marker))),)]
        else:
            raise AssertionError('Unexpected query marker: '+marker)


class NativeWorkflowMigrationRunnerTests(unittest.TestCase):
    def invoke(self, *, apply=False, disposable=False, **faults):
        db = Database(**faults)
        result = runner.run(dict(ENV), apply=apply, disposable=disposable, connect=db.connect)
        return result, db

    def test_incremental_plan_and_disposable_apply_preserve_existing_native_rows(self):
        for apply in (False, True):
            db = Database(incremental=True)
            result = runner.run(dict(ENV), apply=apply, disposable=True, incremental=True, connect=db.connect)
            self.assertEqual(result['status'], 'APPLIED' if apply else 'PLAN_READY', result)
            self.assertEqual(set(result['before']), set(runner.TABLES + runner.BASE_NATIVE_TABLES))
            self.assertEqual(db.native_count, int(apply))
            if apply:
                self.assertEqual(result['before'], result['after'])
                self.assertEqual(result['legacy_bookings_before'], result['legacy_bookings_after'])
                self.assertEqual(db.commits, 1)

    def test_incremental_production_apply_is_blocked_before_connect(self):
        connect = Mock()
        result = runner.run(dict(ENV), apply=True, incremental=True, connect=connect)
        self.assertEqual(result['reason'], 'INCREMENTAL_PRODUCTION_REVIEW_REQUIRED')
        connect.assert_not_called()

    def test_incremental_drift_or_changed_history_rolls_back(self):
        for faults in ({'already_applied': True}, {'legacy_unique': True},
                       {'changed_table': 'v8_booking_current'}, {'occupancy_index': True},
                       {'legacy_changed': True}):
            with self.subTest(faults=faults):
                db = Database(incremental=True, **faults)
                result = runner.run(dict(ENV), apply=True, disposable=True, incremental=True, connect=db.connect)
                self.assertEqual(result['status'], 'BLOCKED', result)
                self.assertEqual(db.commits, 0)

    def test_incremental_delta_tamper_rejected_before_connection(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'migrations'
            path.mkdir()
            for filename in (*runner.SQL_HASHES, runner.INCREMENTAL_FILE):
                (path/filename).write_bytes((runner.ROOT/'migrations'/filename).read_bytes())
            delta = path / runner.INCREMENTAL_FILE
            delta.write_bytes(delta.read_bytes() + b'-- tampered\n')
            connect = Mock()
            result = runner.run(dict(ENV), incremental=True, connect=connect, root=temp)
            self.assertEqual(result['reason'], 'INCREMENTAL_SQL_HASH_MISMATCH')
            connect.assert_not_called()

    def test_plan_default_reads_installed_mode_and_all_rows_without_lock_ddl_or_commit(self):
        result, db = self.invoke()
        self.assertEqual(result['status'], 'PLAN_READY', result)
        self.assertEqual((db.commits,db.rollbacks,db.closes,db.native_count), (0,1,1,0))
        self.assertFalse(any(sql.startswith('LOCK ') for sql,_ in db.queries))
        self.assertIn('default_transaction_read_only=on', db.connect_arguments[1]['options'])
        self.assertEqual(set(result['before']), set(runner.TABLES))
        self.assertEqual(len(result['before']), 12)
        self.assertTrue(result['runtime_acl_compatible'])
        self.assertFalse(result['native_effects_enabled'])

    def test_apply_is_one_transaction_with_both_bodies_and_full_preservation(self):
        result, db = self.invoke(apply=True)
        self.assertEqual(result['status'], 'APPLIED', result)
        self.assertEqual((db.commits,db.rollbacks,db.closes,db.native_count), (1,0,1,2))
        self.assertEqual(result['before'], result['after'])
        queries = [sql for sql,_ in db.queries]
        lock = next(i for i, sql in enumerate(queries) if sql.startswith('LOCK '))
        snapshot = next(i for i, sql in enumerate(queries) if 'v8-native:fingerprint:' in sql)
        ddl = [queries.index(body) for body in db.bodies.values()]
        self.assertLess(lock, snapshot)
        self.assertLess(snapshot, ddl[0])
        self.assertLess(ddl[0], ddl[1])
        self.assertTrue(all('nexus_v7_test.'+table in queries[lock] for table in runner.TABLES))
        self.assertTrue(all(queries.count(body) == 1 for body in db.bodies.values()))
        self.assertTrue(result['new_tables_empty'])
        self.assertEqual(result['legacy_bookings_before'], result['legacy_bookings_after'])
        self.assertIn('nexus_v6_test.bookings', queries[lock])
        self.assertIn('READ COMMITTED, READ WRITE', queries[0])

    def test_hash_pins_exact_sources_and_strips_only_top_level_wrappers(self):
        bodies = runner.migration_bodies()
        for filename, expected in runner.SQL_HASHES.items():
            source = (runner.ROOT/'migrations'/filename).read_bytes()
            self.assertEqual(hashlib.sha256(source).hexdigest(), expected)
            self.assertNotRegex(bodies[filename], r'(?m)^(BEGIN|COMMIT);$')
            self.assertIn('BEGIN', bodies[filename])
        self.assertEqual(set(runner.function_hashes(bodies)), {value[0] for value in runner.NEW_TRIGGERS.values()})

    def test_each_sql_tamper_is_blocked_before_connection(self):
        for changed in runner.SQL_HASHES:
            with self.subTest(changed=changed), tempfile.TemporaryDirectory() as temp:
                path = Path(temp)/'migrations'
                path.mkdir()
                for filename in runner.SQL_HASHES:
                    source = (runner.ROOT/'migrations'/filename).read_bytes()
                    (path/filename).write_bytes(source + (b'-- tampered\n' if filename == changed else b''))
                connect = Mock()
                result = runner.run(dict(ENV), apply=True, connect=connect, root=temp)
                self.assertEqual(result.get('reason'), 'SQL_HASH_MISMATCH')
                connect.assert_not_called()

    def test_every_effect_flag_must_remain_off_including_schema_and_voice(self):
        for flag in runner.OFF_FLAGS:
            for value in ('YES','unexpected',True):
                with self.subTest(flag=flag,value=value):
                    connect = Mock()
                    result = runner.run(dict(ENV, **{flag:value}), apply=True, connect=connect)
                    self.assertEqual(result.get('reason'), 'NATIVE_FEATURES_MUST_REMAIN_OFF')
                    connect.assert_not_called()

    def test_wrong_database_or_owner_dsn_is_blocked_without_ddl(self):
        result, db = self.invoke(apply=True, database='unapproved_database')
        self.assertEqual(result.get('reason'), 'DATABASE_IDENTITY_OR_TRANSACTION_MISMATCH')
        self.assertFalse(any(sql.startswith('LOCK ') for sql,_ in db.queries))
        self.assertEqual(db.native_count, 0)
        connect = Mock()
        result = runner.run(dict(ENV,NEXUS_CATALOG_DATABASE_URL='postgresql://runtime:x@outside/db'),
                            apply=True,connect=connect)
        self.assertEqual(result.get('reason'), 'PRIVATE_OWNER_DSN_REQUIRED')
        connect.assert_not_called()

    def test_existing_mode_or_partial_native_schema_is_never_repaired(self):
        for fault in ({'owner':'other'}, {'function_changed':True}, {'missing_origin_trigger':True},
                      {'already_applied':True}, {'partial_object':True}, {'orphan_function':True},
                      {'missing_base_grant':True}, {'legacy_unique':True}):
            with self.subTest(fault=fault):
                result, db = self.invoke(apply=True, **fault)
                self.assertEqual(result['status'], 'BLOCKED', result)
                self.assertEqual((db.commits,db.rollbacks,db.native_count), (0,1,0))

    def test_deployed_runtime_must_accept_both_old_and_prospective_readonly_acl(self):
        observed = []
        def legacy_only(grants):
            observed.append(grants)
            return not grants & runner.NEW_GRANTS
        with patch.object(runner,'v7_runtime_grants_allowed',legacy_only):
            result, db = self.invoke(apply=True)
        self.assertEqual(result.get('reason'), 'DEPLOYED_RUNTIME_ACL_INCOMPATIBLE')
        self.assertEqual(observed, [BASE_GRANTS, BASE_GRANTS | runner.NEW_GRANTS])
        self.assertEqual((db.commits,db.native_count), (0,0))

    def test_all_existing_rows_including_voice_proofs_are_preserved_or_rolled_back(self):
        for table in runner.TABLES:
            with self.subTest(table=table):
                result, db = self.invoke(apply=True, changed_table=table)
                self.assertEqual(result.get('reason'), 'EXISTING_ROWS_CHANGED')
                self.assertEqual((db.commits,db.rollbacks,db.native_count), (0,1,2))

    def test_after_guards_reject_wrong_functions_triggers_fks_index_view_acl_or_new_rows(self):
        faults = [{'new_function':True},{'new_trigger':True},{'foreign_key':True},
                  {'pending_index':True},{'pending_index_owner':True},{'pending_index_columns':True},
                  {'view_barrier':True},{'extra_grant':True},
                  {'private-acl':True},{'private-functions':True},
                  {'legacy_columns':True},{'occupancy_index':True},{'release_check':True},
                  {'legacy_changed':True},{'legacy_released':True}]
        faults += [{'new_row':name} for name in runner.NEW_TABLES]
        for fault in faults:
            with self.subTest(fault=fault):
                result, db = self.invoke(apply=True, **fault)
                self.assertEqual(result['status'], 'BLOCKED', result)
                self.assertEqual((db.commits,db.rollbacks,db.native_count), (0,1,2))

    def test_second_ddl_failure_rolls_back_first_without_retry_or_private_exception(self):
        for fault in ({'lock_error':True},{'ddl_error':1},{'ddl_error':2}):
            with self.subTest(fault=fault):
                result, db = self.invoke(apply=True, **fault)
                self.assertEqual(result['status'], 'FAILED')
                self.assertNotIn('synthetic-secret', json.dumps(result))
                self.assertEqual((db.commits,db.rollbacks,db.closes), (0,1,1))
                self.assertLessEqual(db.native_count, 2)

    def test_commit_uncertainty_remains_explicit_and_never_retried(self):
        result, db = self.invoke(apply=True, commit_error=True)
        self.assertEqual(result['status'], 'COMMIT_UNVERIFIED')
        self.assertIsNone(result['committed'])
        self.assertEqual((db.commits,db.native_count), (1,2))
        self.assertNotIn('synthetic-secret', json.dumps(result))

    def test_disposable_only_changes_database_of_same_private_owner_connection(self):
        result, db = self.invoke(disposable=True)
        self.assertEqual(result['status'], 'PLAN_READY', result)
        self.assertEqual(db.connect_arguments[0], ENV['NEXUS_CATALOG_DATABASE_URL'])
        self.assertEqual(db.connect_arguments[1]['dbname'], 'v7_disposable')
        self.assertFalse(result['committed'])


if __name__ == '__main__':
    unittest.main()
