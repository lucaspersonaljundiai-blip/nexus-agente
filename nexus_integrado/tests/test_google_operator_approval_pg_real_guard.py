"""Offline gates/collection only; no PostgreSQL, DDL or role is executed."""
import os
import unittest
from unittest.mock import patch
import test_google_operator_approval_pg_real as approval

class ApprovalRealPGGuards(unittest.TestCase):
    def test_own_optin_required_before_inherited_guard(self):
        for env in ({},{'NEXUS_PG_APPROVAL_TESTS':'yes'}):
            with patch.dict(os.environ,env,clear=True),patch.object(approval.candidate,'guard') as base:
                with self.assertRaises(RuntimeError):approval.guard()
                base.assert_not_called()
    def test_all_existing_gates_still_required(self):
        with patch.dict(os.environ,{'NEXUS_PG_APPROVAL_TESTS':approval.OPT_IN},clear=True):
            with self.assertRaises(RuntimeError):approval.guard()
    def test_ambient_pg_rejected_before_lab_root(self):
        env={'NEXUS_PG_APPROVAL_TESTS':approval.OPT_IN,
            'NEXUS_PG_CANDIDATE_TESTS':approval.candidate.OPT_IN,
            'NEXUS_PG_IDENTIFICATION_TESTS':approval.lab.OPT_IN,'PGHOST':'forbidden'}
        with patch.dict(os.environ,env,clear=True),patch.object(approval.lab.pg,'lab_root') as root:
            with self.assertRaises(RuntimeError):approval.guard()
            root.assert_not_called()
    def test_no_connector_fixture_or_role_before_gate(self):
        with patch.object(approval,'guard',side_effect=RuntimeError('denied')),patch.object(approval.candidate,'connect') as connect:
            for action in (approval.connect,approval.review_connect):
                with self.assertRaises(RuntimeError):action()
            connect.assert_not_called()
        with patch.object(approval,'guard',side_effect=RuntimeError('denied')),patch.object(approval.candidate.RealCandidatePGTests,'setUp') as setup:
            with self.assertRaises(RuntimeError):approval.RealApprovalPGTests().setUp()
            setup.assert_not_called()
    def test_exact_eleven_cases_collection_is_not_pg_execution(self):
        cls=approval.RealApprovalPGTests
        self.assertEqual(11,len(unittest.defaultTestLoader.getTestCaseNames(cls)))
        if not(approval.ENABLED and approval.candidate.ENABLED and approval.lab.ENABLED and approval.lab.pg.ENABLED):
            self.assertTrue(cls.__unittest_skip__);self.assertIn('NOT executed',cls.__unittest_skip_why__)

if __name__=='__main__':unittest.main()
