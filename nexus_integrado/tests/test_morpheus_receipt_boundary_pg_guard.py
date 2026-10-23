"""Offline guard/collection tests only; do not execute PostgreSQL."""
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from scripts import morpheus_receipt_boundary_pg_review as review


class BoundaryPostgresGuardTests(unittest.TestCase):
    def test_exact_seven_cases_collect_without_connecting(self):
        database = Mock()
        suite = review.boundary_suite(database)
        self.assertEqual(suite.countTestCases(), 7)
        self.assertEqual(review.CASE_COUNT, 7)
        database.open.assert_not_called()

    def test_invalid_opt_in_stops_before_database_construction(self):
        with patch.object(review.base, 'LocalDatabase') as database:
            with self.assertRaises(RuntimeError):
                review.main(['--lab-root', '/unused', '--opt-in', 'forbidden'])
            database.assert_not_called()

    def test_original_target_guard_is_mandatory(self):
        with patch.object(review.base, 'validate_local_opt_in', side_effect=RuntimeError('blocked')) as guard, \
                patch.object(review.base, 'LocalDatabase') as database:
            with self.assertRaisesRegex(RuntimeError, 'blocked'):
                review.main(['--lab-root', '/fixture', '--opt-in', review.base.MARKER])
            guard.assert_called_once()
            self.assertEqual(guard.call_args.args, ('/fixture',))
            self.assertEqual(guard.call_args.kwargs['opt_in'], review.base.MARKER)
            database.assert_not_called()

    def test_success_requires_exact_count_zero_skips_and_no_failure(self):
        def result(count=7, skipped=(), passed=True):
            return SimpleNamespace(testsRun=count, skipped=skipped, wasSuccessful=lambda: passed)
        self.assertTrue(review.successful(result()))
        for invalid in (result(0), result(6), result(8), result(skipped=[('case', 'not run')]), result(passed=False)):
            self.assertFalse(review.successful(invalid))
