"""Migration transaction gate: use catalog fixtures, never a real DSN/server."""
import hashlib
import json
from pathlib import Path
import re
import tempfile
import unittest
from unittest.mock import Mock

from scripts import v8_apply_intake_mode as runner


ENV = {
    'NEXUS_CATALOG_DATABASE_URL': 'postgresql://nexus_inbox_teste:synthetic-secret@dpg-dbqggalbedkc73dhkn30-a/nexus_whatsapp_inbox_teste?sslmode=require',
    'NEXUS_V8_INTAKE_MODE_ENABLED': 'NO',
}


class Database:
    def __init__(self, **faults):
        self.faults = faults
        self.queries = []
        self.after = False
        self.commits = self.rollbacks = self.closes = 0
        self.apply = False
        self.database = runner.DATABASE

    def connect(self, dsn, **kwargs):
        self.connect_arguments = (dsn, kwargs)
        self.database = kwargs['dbname']
        self.apply = 'default_transaction_read_only=on' not in kwargs['options']
        return self

    def cursor(self):
        return Cursor(self)

    def commit(self):
        self.commits += 1
        if self.faults.get('commit_error'):
            raise RuntimeError('synthetic-secret must never be logged')

    def rollback(self):
        self.rollbacks += 1

    def close(self):
        self.closes += 1


class Cursor:
    def __init__(self, db):
        self.db = db
        self.rows = []

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def fetchall(self):
        return self.rows

    def execute(self, sql, params=None):
        db = self.db
        db.queries.append((sql, params))
        self.rows = []
        if sql.startswith(('SET ', 'LOCK TABLE ')):
            if sql.startswith('LOCK ') and db.faults.get('lock_error'):
                raise RuntimeError('synthetic-secret must never be logged')
            return
        if sql == runner.migration_body():
            if db.faults.get('ddl_error'):
                raise RuntimeError('synthetic-secret must never be logged')
            db.after = True
            return
        marker = re.search(r'/\* v8-mode:([^*]+) \*/', sql).group(1)
        if marker == 'identity':
            self.rows = [(db.faults.get('database', db.database), 'nexus_inbox_teste',
                          'nexus_inbox_teste', 'off' if db.apply else 'on', True)]
        elif marker == 'tables':
            names = list(runner.TABLES)
            if db.after or db.faults.get('already_applied'):
                names += list(runner.NEW_TABLES)
            self.rows = [(name, 'r', db.faults.get('owner', 'nexus_inbox_teste'), 'nexus_inbox_teste') for name in names]
        elif marker == 'columns':
            self.rows = [
                ('v8_session_sessions', 'origin_kind', 'text', True, "'LEGACY_ADOPTION'::text"),
                ('v8_session_sessions', 'fresh_intake_id', 'text', False, None),
                ('v8_session_sessions', 'source_run_id', 'text', False, None),
                ('v8_session_sessions', 'carried_run_id', 'text', False, None),
                ('v8_session_sessions', 'source_revision', 'integer', False, None),
                ('v8_session_sessions', 'source_state_sha256', 'text', False, None),
                ('v8_session_sessions', 'carried_state_sha256', 'text', False, None),
                ('v8_intake_states', 'state_json', 'jsonb', True, None),
                ('v8_intake_states', 'revision', 'bigint', True, '0'),
            ]
            if db.after:
                self.rows.append(('v8_intake_states', 'protocol_version', 'smallint', True, '1'))
        elif marker == 'functions':
            functions = dict(runner.FUNCTION_HASHES)
            if db.after:
                functions.update(runner.MODE_FUNCTION_HASHES)
            self.rows = [(name, False, None, 'nexus_inbox_teste', '0' * 64 if db.faults.get('function_changed') else value)
                         for name, value in functions.items()]
        elif marker == 'triggers':
            triggers = dict(runner.TRIGGERS)
            if db.after:
                triggers.update(runner.MODE_TRIGGERS)
            self.rows = [(table, name, fn, kind, 'O', True, 0, 'nexus_v7_test')
                         for (table, name), (fn, kind) in triggers.items()]
            if db.faults.get('missing_origin_trigger'):
                self.rows = [row for row in self.rows if row[1] != 'v8_session_fresh_origin_guard']
        elif marker == 'constraints':
            origin = ("CHECK (((origin_kind = 'LEGACY_ADOPTION'::text) AND (fresh_intake_id IS NULL) "
                      "AND (source_run_id IS NOT NULL) AND (carried_run_id IS NOT NULL) "
                      "AND (source_revision IS NOT NULL) AND (source_state_sha256 IS NOT NULL) "
                      "AND (carried_state_sha256 IS NOT NULL)) OR ((origin_kind = 'FRESH_INTAKE'::text) "
                      "AND (fresh_intake_id IS NOT NULL) AND (source_run_id IS NULL) "
                      "AND (carried_run_id IS NULL) AND (source_revision IS NULL) "
                      "AND (source_state_sha256 IS NULL) AND (carried_state_sha256 IS NULL)))")
            stage = "CHECK (((state_json ->> 'stage'::text) = ANY (ARRAY[" + ','.join(
                "'" + item + "'::text" for item in runner.STAGES) + '])))'
            if db.faults.get('stage_extra_logic'):
                stage += ' OR TRUE'
            self.rows = [
                ('v8_session_sessions', 'v8_session_exact_origin', 'c', True, origin),
                ('v8_session_sessions', 'v8_session_fresh_intake_unique', 'u', True, 'UNIQUE (fresh_intake_id)'),
                ('v8_session_sessions', 'v8_session_fresh_intake_fk', 'f', True,
                 'FOREIGN KEY (fresh_intake_id) REFERENCES nexus_v7_test.v8_intake_states(intake_id)'),
                ('v8_intake_states', 'v8_intake_versioned_stage' if db.after else 'v8_intake_states_state_json_check',
                 'c', True, stage),
            ]
        elif marker == 'legacy':
            self.rows = [(int(bool(db.faults.get('v2_existing') or db.after and db.faults.get('after_version_changed'))),)]
        elif marker.startswith('fingerprint:'):
            table = marker.split(':')[1]
            digest = hashlib.sha256(table.encode()).hexdigest()
            if db.after and db.faults.get('row_changed') and table == 'v8_session_sessions':
                digest = '0' * 64
            self.rows = [(2, digest)]
        elif marker == 'protected':
            self.rows = [('v8s-solo-20261119-a', 'BOOKED', 1, 12),
                         ('v8s-solo-20261120-b', 'NEEDS_REOFFER', 1, 2)]
            if 'protected' in db.faults:
                self.rows = list(db.faults['protected'])
            if db.after and 'protected_after' in db.faults:
                self.rows = list(db.faults['protected_after'])
        elif marker == 'grants':
            self.rows = [('v8_session_sessions', 'SELECT'), ('v8_session_inbox', 'SELECT'),
                         ('v8_session_inbox', 'INSERT'), ('v8_session_outbox', 'SELECT'),
                         ('v8_intake_states', 'SELECT'), ('v8_intake_inbox', 'SELECT'),
                         ('v8_intake_inbox', 'INSERT'), ('v8_intake_outbox', 'SELECT')]
            if db.after:
                self.rows.append(('v8_intake_audio_outbox', 'SELECT'))
                if db.faults.get('extra_grant'):
                    self.rows.append(('v8_intake_audio_outbox', 'INSERT'))
        elif marker == 'new-counts':
            self.rows = [(0, 1 if db.faults.get('new_row') else 0)]
        elif marker == 'public':
            self.rows = [(1 if db.faults.get('public_grant') else 0,)]
        else:
            raise AssertionError('Unexpected query: ' + marker)


class IntakeModeMigrationRunnerTests(unittest.TestCase):
    def invoke(self, *, apply=False, disposable=False, **faults):
        db = Database(**faults)
        result = runner.run(dict(ENV), apply=apply, disposable=disposable, connect=db.connect)
        return result, db

    def test_plan_default_is_read_only_never_locks_executes_ddl_or_commits(self):
        result, db = self.invoke()
        self.assertEqual(result['status'], 'PLAN_READY')
        self.assertEqual((db.commits, db.rollbacks, db.closes), (0, 1, 1))
        self.assertFalse(db.after)
        self.assertFalse(any(sql.startswith('LOCK') for sql, _ in db.queries))
        self.assertIn('default_transaction_read_only=on', db.connect_arguments[1]['options'])

    def test_apply_locks_all_preserved_tables_before_data_snapshot_and_commits_once(self):
        result, db = self.invoke(apply=True)
        self.assertEqual(result['status'], 'APPLIED')
        self.assertEqual((db.commits, db.rollbacks, db.closes), (1, 0, 1))
        queries = [sql for sql, _ in db.queries]
        lock = next(i for i, sql in enumerate(queries) if sql.startswith('LOCK TABLE '))
        snapshot = next(i for i, sql in enumerate(queries) if 'v8-mode:fingerprint:' in sql)
        ddl = queries.index(runner.migration_body())
        self.assertLess(lock, snapshot)
        self.assertLess(snapshot, ddl)
        self.assertEqual(queries.count(runner.migration_body()), 1)
        self.assertTrue(all('nexus_v7_test.' + table in queries[lock] for table in runner.TABLES))
        self.assertEqual(result['before'], result['after'])
        self.assertTrue(result['existing_rows_preserved'])
        self.assertIn('READ COMMITTED, READ WRITE', queries[0])

    def test_source_hash_and_function_body_hashes_match_actual_reviewed_migrations(self):
        self.assertEqual(hashlib.sha256((runner.ROOT/'migrations/v8_intake_mode.sql').read_bytes()).hexdigest(), runner.SQL_SHA256)
        body = runner.migration_body()
        self.assertNotRegex(body, r'(?m)^(BEGIN|COMMIT);$')
        self.assertIn('BEGIN\n', body)
        for filename, wanted in [('v8_durable_session.sql', runner.FUNCTION_HASHES),
                                 ('v8_fresh_intake.sql', runner.FUNCTION_HASHES),
                                 ('v8_intake_mode.sql', runner.MODE_FUNCTION_HASHES)]:
            text = (runner.ROOT/'migrations'/filename).read_text()
            for name, function_body in re.findall(r'CREATE OR REPLACE FUNCTION\s+nexus_v7_test\.([a-z_0-9]+)\(\).*?\bAS\s*\$\$(.*?)\$\$;', text, re.S):
                self.assertEqual(hashlib.sha256(function_body.encode()).hexdigest(), wanted[name])

    def test_tampered_sql_is_refused_before_connecting(self):
        connect = Mock()
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)/'migrations'
            path.mkdir()
            (path/'v8_intake_mode.sql').write_text('BEGIN;\nDROP TABLE protected;\nCOMMIT;\n')
            result = runner.run(dict(ENV), apply=True, connect=connect, root=temp)
        self.assertEqual(result['reason'], 'SQL_HASH_MISMATCH')
        connect.assert_not_called()

    def test_origin_check_preserves_boolean_precedence_not_only_tokens(self):
        first = "origin_kind='LEGACY_ADOPTION' AND fresh_intake_id IS NULL"
        second = "origin_kind='FRESH_INTAKE' AND fresh_intake_id IS NOT NULL"
        correct = 'CHECK ((' + first + ') OR (' + second + '))'
        wrong = 'CHECK (((' + first + ") OR origin_kind='FRESH_INTAKE') AND fresh_intake_id IS NOT NULL)"
        self.assertEqual(runner._flat(correct), runner._flat(wrong))
        self.assertNotEqual(runner._boolean_check(correct), runner._boolean_check(wrong))

    def test_voice_flag_and_wrong_private_dsn_fail_before_connection(self):
        for changed in ({'NEXUS_V8_INTAKE_MODE_ENABLED': 'YES'},
                        {'NEXUS_V8_INTAKE_MODE_ENABLED': 'unexpected'},
                        {'NEXUS_CATALOG_DATABASE_URL': 'postgresql://nexus_v6_runtime:x@outside/db'}):
            with self.subTest(changed=list(changed)):
                env = dict(ENV, **changed)
                connect = Mock()
                self.assertEqual(runner.run(env, apply=True, connect=connect)['status'], 'BLOCKED')
                connect.assert_not_called()

    def test_wrong_database_is_refused_before_lock_or_ddl(self):
        result, db = self.invoke(apply=True, database='another_database')
        self.assertEqual(result['reason'], 'DATABASE_IDENTITY_OR_TRANSACTION_MISMATCH')
        self.assertFalse(any(sql.startswith('LOCK ') for sql, _ in db.queries))
        self.assertFalse(db.after)

    def test_owner_trigger_function_stage_and_existing_mode_guards_stop_before_ddl(self):
        for fault in ({'owner': 'different_owner'}, {'missing_origin_trigger': True},
                      {'function_changed': True}, {'stage_extra_logic': True},
                      {'already_applied': True}, {'v2_existing': True}):
            with self.subTest(fault=fault):
                result, db = self.invoke(apply=True, **fault)
                self.assertEqual(result['status'], 'BLOCKED')
                self.assertFalse(db.after)
                self.assertEqual((db.commits, db.rollbacks, db.closes), (0, 1, 1))

    def test_after_checks_rollback_if_data_version_new_table_or_grants_change(self):
        for fault in ('row_changed', 'after_version_changed', 'new_row', 'extra_grant', 'public_grant'):
            with self.subTest(fault=fault):
                result, db = self.invoke(apply=True, **{fault: True})
                self.assertEqual(result['status'], 'BLOCKED')
                self.assertTrue(db.after)
                self.assertEqual((db.commits, db.rollbacks, db.closes), (0, 1, 1))

    def test_database_errors_are_sanitized_and_rolled_back_without_retry(self):
        for fault in ('lock_error', 'ddl_error'):
            with self.subTest(fault=fault):
                result, db = self.invoke(apply=True, **{fault: True})
                self.assertEqual(result['status'], 'FAILED')
                self.assertNotIn('synthetic-secret', json.dumps(result))
                self.assertEqual((db.commits, db.rollbacks, db.closes), (0, 1, 1))

    def test_commit_uncertainty_is_never_reported_as_rolled_back_or_applied(self):
        result, db = self.invoke(apply=True, commit_error=True)
        self.assertEqual(result['status'], 'COMMIT_UNVERIFIED')
        self.assertIsNone(result['committed'])
        self.assertEqual(db.commits, 1)
        self.assertNotIn('synthetic-secret', json.dumps(result))

    def test_disposable_mode_only_overrides_database_and_retains_pinned_owner_dsn(self):
        result, db = self.invoke(disposable=True)
        self.assertEqual(result['status'], 'PLAN_READY')
        self.assertEqual(db.connect_arguments[0], ENV['NEXUS_CATALOG_DATABASE_URL'])
        self.assertEqual(db.connect_arguments[1]['dbname'], 'v7_disposable')

    BOOKED = ('v8s-solo-20261119-a', 'BOOKED', 1, 12)
    EXPIRED = ('v8s-solo-20261120-b', 'EXPIRED', 1, 3)

    def test_observed_terminal_expiry_of_unselected_offer_is_accepted(self):
        for apply in (False, True):
            with self.subTest(apply=apply):
                result, db = self.invoke(apply=apply, protected=[self.BOOKED, self.EXPIRED])
                self.assertEqual(result['status'], 'APPLIED' if apply else 'PLAN_READY')
                self.assertEqual(result['protected_sessions'], [
                    {'session': 'previous', 'phase': 'BOOKED', 'generation': 1, 'revision': 12},
                    {'session': 'current', 'phase': 'EXPIRED', 'generation': 1, 'revision': 3}])
                self.assertEqual(db.commits, 1 if apply else 0)

    def test_any_other_protected_phase_or_shape_blocks_before_lock_or_ddl(self):
        current = 'v8s-solo-20261120-b'
        cases = {
            'booked_session_moved': [('v8s-solo-20261119-a', 'EXPIRED', 1, 12), self.EXPIRED],
            'booked_session_cancelled': [('v8s-solo-20261119-a', 'NEEDS_REOFFER', 1, 13), self.EXPIRED],
            'current_reopened': [self.BOOKED, (current, 'OFFERED', 2, 4)],
            'current_booked': [self.BOOKED, (current, 'BOOKED', 1, 4)],
            'current_hold': [self.BOOKED, (current, 'HOLD', 1, 4)],
            'current_missing': [self.BOOKED],
            'booked_missing': [self.EXPIRED],
            'duplicate_row': [self.BOOKED, self.EXPIRED, self.EXPIRED],
            'unknown_extra': [self.BOOKED, self.EXPIRED, ('v8s-other', 'EXPIRED', 1, 1)],
            'no_rows': [],
        }
        for name, rows in cases.items():
            with self.subTest(case=name):
                for apply in (False, True):
                    result, db = self.invoke(apply=apply, protected=rows)
                    self.assertEqual(result['status'], 'BLOCKED')
                    self.assertEqual(result['reason'], 'PROTECTED_SESSION_PHASE_UNEXPECTED')
                    self.assertFalse(db.after)
                    self.assertEqual(db.commits, 0)

    def test_phase_change_during_apply_rolls_back_even_when_both_phases_are_allowed(self):
        before = [self.BOOKED, ('v8s-solo-20261120-b', 'NEEDS_REOFFER', 1, 2)]
        result, db = self.invoke(apply=True, protected=before, protected_after=[self.BOOKED, self.EXPIRED])
        self.assertEqual(result['status'], 'BLOCKED')
        self.assertEqual(result['reason'], 'PROTECTED_SESSIONS_CHANGED')
        self.assertTrue(db.after)
        self.assertEqual((db.commits, db.rollbacks), (0, 1))

    def test_disposable_mode_still_skips_operational_phase_expectation(self):
        result, _ = self.invoke(disposable=True, protected=[])
        self.assertEqual(result['status'], 'PLAN_READY')


if __name__ == '__main__':
    unittest.main()