"""Offline guards only; no PostgreSQL server, socket, credentials or DDL."""
import os
from pathlib import Path
import unittest
from unittest.mock import patch
import test_google_operator_login_pg_real as candidate


class OperatorLoginRealPGGuardTests(unittest.TestCase):
    def test_missing_opt_in_denies_before_original_guard(self):
        with patch.dict(os.environ,{},clear=True),patch.object(candidate.pg,'lab_root') as root:
            with self.assertRaises(RuntimeError):candidate.operator_lab()
            root.assert_not_called()

    def test_wrong_opt_in_denies_before_original_guard(self):
        with patch.dict(os.environ,{'NEXUS_PG_OPERATOR_LOGIN_TESTS':'yes'},clear=True),patch.object(candidate.pg,'lab_root') as root:
            with self.assertRaises(RuntimeError):candidate.operator_lab()
            root.assert_not_called()

    def test_correct_opt_in_does_not_bypass_original_guard(self):
        with patch.dict(os.environ,{'NEXUS_PG_OPERATOR_LOGIN_TESTS':candidate.OPT_IN},clear=True),patch.object(candidate.pg,'ENABLED',False):
            with self.assertRaisesRegex(RuntimeError,'Local PostgreSQL test opt-in'):
                candidate.operator_lab()

    def test_delegates_exact_original_lab_without_new_dsn(self):
        expected=Path('/synthetic/pg-local-lab')
        with patch.dict(os.environ,{'NEXUS_PG_OPERATOR_LOGIN_TESTS':candidate.OPT_IN},clear=True),patch.object(candidate.pg,'lab_root',return_value=expected) as root:
            self.assertEqual(expected,candidate.operator_lab());root.assert_called_once_with()

    def test_connector_denial_prevents_any_original_connection(self):
        for admin in (False,True):
            with self.subTest(admin=admin),patch.object(candidate,'operator_lab',side_effect=RuntimeError('Denied')),patch.object(candidate.pg,'connect') as connect:
                with self.assertRaises(RuntimeError):candidate.connect(admin=admin)
                connect.assert_not_called()

    def test_setup_cleanup_and_seeding_guard_precedes_connection(self):
        case=candidate.RealOperatorLoginPostgresTests()
        for action in (case.setUp,case.cleanup_schema,lambda:case.seed_approval(None)):
            with self.subTest(action=action),patch.object(candidate,'operator_lab',side_effect=RuntimeError('Denied')),patch.object(candidate,'connect') as connect:
                with self.assertRaises(RuntimeError):action()
                connect.assert_not_called()

    def test_collection_is_twelve_cases_and_default_skip_is_explicit(self):
        cls=candidate.RealOperatorLoginPostgresTests
        self.assertEqual(12,len(unittest.defaultTestLoader.getTestCaseNames(cls)))
        if not(candidate.pg.ENABLED and candidate.ENABLED):
            self.assertTrue(cls.__unittest_skip__)
            self.assertIn('NOT executed',cls.__unittest_skip_why__)


if __name__=='__main__':unittest.main()
