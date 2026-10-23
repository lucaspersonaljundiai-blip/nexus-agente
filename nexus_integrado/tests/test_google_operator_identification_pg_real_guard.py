"""Offline safety guards; no SQL/socket/VM executable is run here."""
import os
import unittest
from unittest.mock import patch
import test_google_operator_identification_pg_real as candidate

class IdentificationRealPGGuards(unittest.TestCase):
    def test_missing_or_wrong_optin_denies_before_base_guard(self):
        for env in ({},{'NEXUS_PG_IDENTIFICATION_TESTS':'yes'}):
            with patch.dict(os.environ,env,clear=True),patch.object(candidate.pg,'lab_root') as base:
                with self.assertRaises(RuntimeError):candidate.guard()
                base.assert_not_called()
    def test_ambient_pg_configuration_denied(self):
        with patch.dict(os.environ,{'NEXUS_PG_IDENTIFICATION_TESTS':candidate.OPT_IN,'PGHOST':'fixture'},clear=True),patch.object(candidate.pg,'lab_root') as base:
            with self.assertRaises(RuntimeError):candidate.guard()
            base.assert_not_called()
    def test_correct_optin_still_requires_existing_marked_lab(self):
        with patch.dict(os.environ,{'NEXUS_PG_IDENTIFICATION_TESTS':candidate.OPT_IN},clear=True),patch.object(candidate.pg,'ENABLED',False):
            with self.assertRaises(RuntimeError):candidate.guard()
    def test_connection_guard_precedes_driver(self):
        with patch.object(candidate,'guard',side_effect=RuntimeError('denied')),patch.object(candidate.pg,'connect') as connection:
            with self.assertRaises(RuntimeError):candidate.connect()
            connection.assert_not_called()
    def test_setup_cleanup_seed_denial_before_sql(self):
        case=candidate.RealIdentificationPGTests()
        for action in (case.setUp,case.cleanup,case.seed):
            with patch.object(candidate,'guard',side_effect=RuntimeError('denied')),patch.object(candidate,'connect') as connection:
                with self.assertRaises(RuntimeError):action()
                connection.assert_not_called()
    def test_nine_real_cases_collection_is_not_execution(self):
        cls=candidate.RealIdentificationPGTests
        self.assertEqual(9,len(unittest.defaultTestLoader.getTestCaseNames(cls)))
        if not(candidate.pg.ENABLED and candidate.ENABLED):
            self.assertTrue(cls.__unittest_skip__);self.assertIn('NOT executed',cls.__unittest_skip_why__)

if __name__=='__main__':unittest.main()
