"""Offline opt-in tests only; no PostgreSQL process, socket or database use."""
import os
from pathlib import Path
import unittest
from unittest.mock import patch
import test_google_oauth_identity_pg_real as candidate


class IdentityPostgresGuardTests(unittest.TestCase):
    def test_missing_oidc_opt_in_rejects_before_original_lab_access(self):
        with patch.dict(os.environ,{},clear=True),patch.object(candidate.pg,'lab_root') as original:
            with self.assertRaises(RuntimeError):candidate.oidc_lab()
            original.assert_not_called()

    def test_oidc_opt_in_cannot_bypass_original_postgres_guard(self):
        with patch.dict(os.environ,{'NEXUS_PG_OIDC_TESTS':candidate.OIDC_OPT_IN},clear=True), \
                patch.object(candidate.pg,'ENABLED',False):
            with self.assertRaisesRegex(RuntimeError,'Local PostgreSQL test opt-in'):
                candidate.oidc_lab()

    def test_valid_opt_in_delegates_existing_guard_not_new_dsn(self):
        expected=Path('/synthetic/pg-local-lab')
        with patch.dict(os.environ,{'NEXUS_PG_OIDC_TESTS':candidate.OIDC_OPT_IN},clear=True), \
                patch.object(candidate.pg,'lab_root',return_value=expected) as original:
            self.assertEqual(expected,candidate.oidc_lab())
            original.assert_called_once_with()

    def test_fixture_setup_never_connects_before_lab_guard(self):
        case=candidate.RealIdentityPostgresTests()
        for action in (case.setUp,case.cleanup_schema):
            with self.subTest(action=action.__name__), \
                    patch.object(candidate,'oidc_lab',side_effect=RuntimeError('Guard rejected')), \
                    patch.object(candidate.pg,'connect') as connect:
                with self.assertRaises(RuntimeError):action()
                connect.assert_not_called()

    def test_exact_eight_real_cases_and_runner_fail_on_skips(self):
        names=unittest.defaultTestLoader.getTestCaseNames(candidate.RealIdentityPostgresTests)
        self.assertEqual(8,len(names))
        text=(Path(__file__).resolve().parents[1]/'scripts'/'run_oauth_pg_lab.py').read_text()
        for required in ('test_google_oauth_identity_pg_real','test_google_oauth_identity_pg_guard',
                         "NEXUS_PG_OIDC_TESTS='local-synthetic-oidc-only'",'result.testsRun == 158','not result.skipped'):
            self.assertIn(required,text)


if __name__=='__main__':unittest.main()
