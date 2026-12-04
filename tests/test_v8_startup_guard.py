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
