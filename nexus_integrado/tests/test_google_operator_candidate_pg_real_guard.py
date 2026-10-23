"""Offline gates only; no PostgreSQL connection/schema/test is executed."""
import os
import unittest
from unittest.mock import patch
import test_google_operator_candidate_pg_real as candidate

class CandidateRealPGGuards(unittest.TestCase):
    def test_missing_or_wrong_candidate_optin_denied_before_base(self):
        for env in ({},{'NEXUS_PG_CANDIDATE_TESTS':'yes'}):
            with patch.dict(os.environ,env,clear=True),patch.object(candidate.lab,'guard') as base:
                with self.assertRaises(RuntimeError):candidate.guard()
                base.assert_not_called()
    def test_candidate_optin_still_requires_identification_guard(self):
        with patch.dict(os.environ,{'NEXUS_PG_CANDIDATE_TESTS':candidate.OPT_IN},clear=True):
            with self.assertRaises(RuntimeError):candidate.guard()
    def test_ambient_pg_denied_through_existing_guard(self):
        env={'NEXUS_PG_CANDIDATE_TESTS':candidate.OPT_IN,
             'NEXUS_PG_IDENTIFICATION_TESTS':candidate.lab.OPT_IN,'PGHOST':'fixture'}
        with patch.dict(os.environ,env,clear=True),patch.object(candidate.lab.pg,'lab_root') as root:
            with self.assertRaises(RuntimeError):candidate.guard()
            root.assert_not_called()
    def test_guard_before_connection_and_fixture_ddl(self):
        with patch.object(candidate,'guard',side_effect=RuntimeError('denied')),patch.object(candidate.lab,'connect') as connect:
            with self.assertRaises(RuntimeError):candidate.connect()
            connect.assert_not_called()
        with patch.object(candidate,'guard',side_effect=RuntimeError('denied')),patch.object(candidate.lab.RealIdentificationPGTests,'setUp') as setup:
            with self.assertRaises(RuntimeError):candidate.RealCandidatePGTests().setUp()
            setup.assert_not_called()
    def test_collection_exact_seven_is_not_pg_execution(self):
        cls=candidate.RealCandidatePGTests
        self.assertEqual(7,len(unittest.defaultTestLoader.getTestCaseNames(cls)))
        if not(candidate.ENABLED and candidate.lab.ENABLED and candidate.lab.pg.ENABLED):
            self.assertTrue(cls.__unittest_skip__);self.assertIn('NOT executed',cls.__unittest_skip_why__)

if __name__=='__main__':unittest.main()
