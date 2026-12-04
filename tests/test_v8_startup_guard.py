"""Startup must never build or tick a worker after migration failure."""
import unittest
from unittest.mock import patch
from scripts import v8_apply_multi_unrouted as migration
from scripts import v8_session_worker as worker


class StartupGuardTests(unittest.TestCase):
    def test_migration_failure_aborts_before_worker_factory(self):
        for status in ('FAILED', 'REFUSED_CONTENT', 'GRANTS_UNEXPECTED'):
            with self.subTest(status=status), \
                 patch.object(migration, 'maybe_apply', return_value=status), \
                 patch.object(worker, 'build_worker') as build:
                with self.assertRaises(SystemExit) as result:
                    worker.main()
                self.assertEqual(result.exception.code, 1)
                build.assert_not_called()

    def test_migration_runner_exception_aborts_before_worker_factory(self):
        with patch.object(migration, 'require_worker_startup', side_effect=RuntimeError('secret')), \
             patch.object(worker, 'build_worker') as build:
            self.assertEqual(worker.main(), 1)
            build.assert_not_called()

    def test_requested_migration_cannot_be_skipped(self):
        with patch.object(migration, 'maybe_apply', return_value='SKIPPED'):
            with self.assertRaises(SystemExit) as result:
                migration.require_worker_startup({migration.FLAG: migration.FLAG_VALUE})
            self.assertEqual(result.exception.code, 1)

    def test_schema_failure_fails_closed(self):
        for outcome in (False, RuntimeError('secret')):
            with self.subTest(outcome=outcome):
                logs = []
                with patch.object(migration, 'schema_ready',
                                  side_effect=outcome if isinstance(outcome, Exception) else None,
                                  return_value=False):
                    with self.assertRaises(SystemExit) as result:
                        migration.require_schema(lambda: None, log=logs.append)
                    self.assertEqual(result.exception.code, 1)
                self.assertTrue(logs)
                self.assertNotIn('secret', ''.join(logs))

    def test_worker_schema_preflight_uses_only_existing_owner_connection(self):
        from scripts import v6_private_pilot_runtime as runtime
        env = {'RENDER_SERVICE_ID': runtime.WORKER, 'NEXUS_V8_MULTI_PATIENT': 'YES'}
        with patch.object(migration, 'maybe_apply', return_value='SKIPPED'), \
             patch.object(runtime, 'owner_connection', return_value='owner') as owner, \
             patch.object(migration, 'schema_ready', side_effect=lambda connect: connect() == 'owner'):
            migration.require_worker_startup(env)
        owner.assert_called_once_with(env)

    def test_requested_migration_uses_existing_authorized_worker_only(self):
        from scripts import v6_private_pilot_runtime as runtime
        env = {'RENDER_SERVICE_ID': runtime.WORKER, migration.FLAG: migration.FLAG_VALUE}
        with patch.object(runtime, 'owner_connection', return_value='owner'), \
             patch.object(migration, 'apply', side_effect=lambda connect, **kw: 'APPLIED' if connect() == 'owner' else 'FAILED'):
            migration.require_worker_startup(env)

    def test_wrong_worker_is_refused_in_multi_mode(self):
        with patch.object(migration, 'maybe_apply', return_value='SKIPPED'):
            with self.assertRaises(SystemExit) as result:
                migration.require_worker_startup({'NEXUS_V8_MULTI_PATIENT':'YES'})
        self.assertEqual(result.exception.code, 1)

    def test_native_schema_gate_requires_worker_identity_and_owner_connection(self):
        from scripts import v6_private_pilot_runtime as runtime
        env={'NEXUS_V8_NATIVE_SCHEMA_READY':'YES','NEXUS_V8_BOOKING_CHANGES_ENABLED':'YES'}
        with patch.object(migration,'maybe_apply',return_value='SKIPPED'):
            with self.assertRaises(SystemExit):
                migration.require_worker_startup(env)
            env['RENDER_SERVICE_ID']=runtime.WORKER
            with patch.object(runtime,'owner_connection',return_value='owner'), \
                 patch.object(migration,'native_slot_release_ready',side_effect=lambda connect:connect()=='owner'):
                migration.require_worker_startup(env)

    def test_native_schema_check_exception_fails_closed_without_private_detail(self):
        logs=[]
        with patch.object(migration,'native_slot_release_ready',side_effect=RuntimeError('private detail')):
            with self.assertRaises(SystemExit) as raised:
                migration.require_native_slot_release(lambda:None,log=logs.append)
        self.assertEqual(raised.exception.code,1)
        self.assertNotIn('private detail',''.join(logs))
