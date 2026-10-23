"""Offline guard checks. These do NOT execute the three PostgreSQL cases."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch,Mock
import test_family_receipts_pg_real as suite

class ReceiptPGGuardTests(unittest.TestCase):
    def test_optins_and_marker_required_before_connection(self):
        with patch.dict(os.environ,{},clear=True):
            with self.assertRaises(RuntimeError):suite.guard()
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)/'pg-local-lab';root.mkdir()
            env={'NEXUS_PG_REAL_TESTS':'local-synthetic-only','NEXUS_PG_RECEIPTS_TESTS':suite.OPT,'NEXUS_PG_TEST_ROOT':str(root)}
            with patch.dict(os.environ,env,clear=True):
                with self.assertRaises(FileNotFoundError):suite.guard()
                (root/'LOCAL_SYNTHETIC_ONLY').write_text('wrong')
                with self.assertRaises(RuntimeError):suite.guard()
                (root/'LOCAL_SYNTHETIC_ONLY').write_text('nexus-oauth-local-lab-v1')
                self.assertEqual(root.resolve(),suite.guard())
                with patch.dict(os.environ,{'PGHOST':'remote.invalid'}):
                    with self.assertRaises(RuntimeError):suite.guard()
    def test_exact_three_cases_and_guard_before_driver(self):
        names=unittest.defaultTestLoader.getTestCaseNames(suite.RealReceiptSchemaTests)
        self.assertEqual(3,len(names))
        case=suite.RealReceiptSchemaTests(names[0]);case.driver=Mock()
        with patch.dict(os.environ,{},clear=True):
            with self.assertRaises(RuntimeError):case.connect()
        case.driver.assert_not_called()
    def test_observer_forwards_real_selects_but_rejects_runtime_ddl(self):
        driver=Mock();queries=[];cur=suite.ObservedCursor(driver,queries)
        cur.execute('SELECT * FROM pg_catalog.pg_constraint',('fixture',))
        driver.execute.assert_called_once_with('SELECT * FROM pg_catalog.pg_constraint',('fixture',))
        for statement in ('CREATE TABLE x(y int)','ALTER TABLE x ADD y int','GRANT SELECT ON x TO y'):
            with self.assertRaises(AssertionError):cur.execute(statement)
        self.assertEqual(1,driver.execute.call_count)

if __name__=='__main__':unittest.main()
