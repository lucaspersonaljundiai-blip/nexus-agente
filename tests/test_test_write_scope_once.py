import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import run_test_write_scope_once as runner
from unittest.mock import MagicMock,patch
from datetime import datetime,timezone
import unittest

class OnceBoundary(unittest.TestCase):
    def exercise(self,*,uncertain=False,post=False,pre=False):
        con=MagicMock();con.autocommit=False
        if uncertain:con.commit.side_effect=RuntimeError('secret-do-not-output')
        checks=[None,RuntimeError('secret-do-not-output')] if post else [None,None]
        with patch.object(runner,'authenticated_inputs',side_effect=PermissionError() if pre else None,return_value={}),patch.object(runner,'stage_renewal',return_value={'expires_at':datetime.now(timezone.utc)}) as stage,patch.object(runner,'verify_result',side_effect=checks) as verify,patch.object(runner.acl,'metadata',return_value={}):
            result=runner.execute_once(con,cipher=None,index=None,fields={})
        self.assertNotIn('secret',str(result));self.assertFalse(result['retry_allowed'])
        self.assertLessEqual(stage.call_count,1);self.assertLessEqual(con.commit.call_count,1)
        return result,con,stage,verify
    def test_success_verifies_before_and_after_single_commit(self):
        r,c,s,v=self.exercise();self.assertEqual(r['status'],'WRITE_SCOPE_RENEWED_POSTCOMMIT_VERIFIED');self.assertEqual(v.call_count,2);self.assertEqual(c.commit.call_count,1)
    def test_uncertain_commit_never_repeats(self):self.assertEqual(self.exercise(uncertain=True)[0]['status'],'STATE_UNCONFIRMED_DO_NOT_RETRY')
    def test_postcommit_failure_never_repeats(self):self.assertEqual(self.exercise(post=True)[0]['status'],'STATE_UNCONFIRMED_DO_NOT_RETRY')
    def test_refused_inputs_never_write_or_commit(self):
        r,c,s,v=self.exercise(pre=True);s.assert_not_called();c.commit.assert_not_called();self.assertEqual(r['status'],'REFUSED_BEFORE_COMMIT')

if __name__=='__main__':unittest.main()
