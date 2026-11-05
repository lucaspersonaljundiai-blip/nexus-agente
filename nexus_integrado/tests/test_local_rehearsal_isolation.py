"""Safety boundaries for the opt-in disposable PostgreSQL rehearsal."""
import importlib.util
from pathlib import Path
import unittest
from unittest.mock import patch

PATH = Path(__file__).resolve().parents[2] / 'scripts/local_db/ephemeral_local.py'
spec = importlib.util.spec_from_file_location('local_rehearsal_helper', PATH)
e = importlib.util.module_from_spec(spec)
spec.loader.exec_module(e)
DSN = 'postgresql://nexus_pilot_runtime_v1:synthetic@127.0.0.1:5432/nexus_pilot_local?sslmode=require&require_auth=scram-sha-256'
DB = e.PREFIX + 'a' * 32


class RehearsalIsolationTests(unittest.TestCase):
    def test_source_rejects_remote_admin_and_other_database_before_io(self):
        variants = [DSN.replace('127.0.0.1', 'remote.invalid'),
                    DSN.replace(e.ROLE, 'postgres'),
                    DSN.replace('/nexus_pilot_local?', '/production?'),
                    DSN.replace(':5432/', ':6543/'),
                    DSN.replace('sslmode=require', 'sslmode=disable'),
                    DSN.replace('require_auth=scram-sha-256', 'require_auth=password')]
        for dsn in variants:
            with self.subTest(dsn=dsn), patch.object(e, 'maintenance') as io:
                with self.assertRaises(ValueError), e.ephemeral_database(dsn):
                    self.fail('yielded unsafe target')
                io.assert_not_called()

    def test_query_overrides_duplicates_and_fragments_rejected(self):
        for extra in ['&dbname=nexus_pilot_local', '&host=remote.invalid',
                      '&hostaddr=192.0.2.1', '&service=other', '&user=postgres',
                      '&sslmode=disable', '#fragment']:
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                e.checked_dsn(DSN + extra, 'nexus_pilot_local')

    def test_drop_rejects_persistent_or_injected_names_before_io(self):
        for db in ['nexus_pilot_local', 'postgres', e.PREFIX + 'a' * 31,
                   DB + ';DROP DATABASE nexus_pilot_local', None]:
            with patch.object(e, 'maintenance') as io:
                with self.assertRaises(ValueError):
                    e.drop_owned(db, 123)
                io.assert_not_called()

    def test_drop_rejects_unrecorded_oid(self):
        for oid in [0, -1, '123', True, None]:
            with patch.object(e, 'maintenance') as io:
                with self.assertRaises(ValueError):
                    e.drop_owned(DB, oid)
                io.assert_not_called()

    def test_identity_or_owner_change_retains_database(self):
        for row in ['124|postgres', '123|someone_else', '']:
            with patch.object(e, 'maintenance', return_value=row) as io:
                with self.assertRaises(RuntimeError):
                    e.drop_owned(DB, 123)
                self.assertEqual(io.call_count, 1)
                self.assertNotIn('DROP', io.call_args.args[0])

    def test_matching_database_is_dropped_without_force(self):
        with patch.object(e, 'maintenance', side_effect=['123|postgres', '']) as io:
            e.drop_owned(DB, 123)
            self.assertEqual(io.call_args.args[0], 'DROP DATABASE ' + DB + ';')

    def test_active_connection_failure_is_not_forced(self):
        with patch.object(e, 'maintenance', side_effect=['123|postgres', RuntimeError('busy')]) as io:
            with self.assertRaises(RuntimeError):
                e.drop_owned(DB, 123)
            self.assertEqual(io.call_count, 2)
            self.assertNotIn('FORCE', io.call_args.args[0])

    def test_context_success_and_failure_clean_only_created_database(self):
        for fail in [False, True]:
            queries = []
            def io(sql, database='postgres'):
                queries.append((sql, database))
                return '123|postgres' if sql.startswith('SELECT oid,') else ''
            with patch.object(e, 'maintenance', side_effect=io):
                try:
                    with e.ephemeral_database(DSN) as (dsn, name):
                        e.exclusive_name(name)
                        self.assertNotEqual(name, 'nexus_pilot_local')
                        self.assertEqual(e.checked_dsn(dsn, name).path, '/' + name)
                        if fail:
                            raise LookupError('synthetic interruption')
                except LookupError:
                    self.assertTrue(fail)
            self.assertEqual(queries[-1], ('DROP DATABASE ' + name + ';', 'postgres'))
            install = [q for q, target in queries if target == name]
            self.assertEqual(len(install), 1)
            self.assertNotIn("current_database()<>'nexus_pilot_local'", install[0])
            self.assertNotIn('nexus_pilot_local', '\n'.join(q for q, _ in queries))

    def test_install_failure_cleans_verified_new_database(self):
        calls = []
        def io(sql, database='postgres'):
            calls.append(sql)
            if sql.startswith('SELECT oid,'):
                return '123|postgres'
            if sql.startswith('BEGIN;'):
                raise RuntimeError('synthetic install failure')
            return ''
        with patch.object(e, 'maintenance', side_effect=io):
            with self.assertRaises(RuntimeError), e.ephemeral_database(DSN):
                self.fail('installation should fail')
        self.assertTrue(calls[-1].startswith('DROP DATABASE ' + e.PREFIX))

    def test_unverified_creation_is_retained(self):
        with patch.object(e, 'maintenance', side_effect=['', '123|not-postgres']) as io:
            with self.assertRaises(RuntimeError), e.ephemeral_database(DSN):
                self.fail('identity should fail')
            self.assertEqual(io.call_count, 2)

    def test_changed_schema_guard_prevents_install(self):
        with patch.object(e, 'maintenance', side_effect=['', '123|postgres', '', '123|postgres', '']) as io:
            with patch.object(e.Path, 'read_text', return_value='CREATE TABLE unexpected(x int);'):
                with self.assertRaises(RuntimeError), e.ephemeral_database(DSN):
                    self.fail('guard should fail')
            self.assertFalse(any(c.args[0].startswith('BEGIN;') for c in io.call_args_list))

    def test_maintenance_refuses_persistent_database(self):
        with patch.object(e.subprocess, 'run') as run:
            with self.assertRaises(ValueError):
                e.maintenance('DELETE FROM anything', 'nexus_pilot_local')
            run.assert_not_called()
