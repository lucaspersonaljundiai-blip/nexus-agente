import contextlib
import io
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import MagicMock,patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import install_inert_test_config_approver as install


class InertConfigBoundary(unittest.TestCase):
    def env(self):return dict(RENDER_SERVICE_ID=install.scope.SERVICE,PILOT_DATABASE_ADMIN_DSN='host=dpg-dbqggalbedkc73dhkn30-a dbname=nexus_whatsapp_inbox_teste user=nexus_inbox_teste password=fixture-secret')
    def test_no_flag_does_not_connect(self):
        with patch.object(sys,'argv',['install']),patch('psycopg.connect') as connect,contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(install.main(),1);connect.assert_not_called()
    def test_wrong_target_does_not_connect(self):
        env=self.env();env['PILOT_DATABASE_ADMIN_DSN']='host=foreign dbname=production user=other password=fixture-secret'
        with patch.object(sys,'argv',['install',install.FLAG]),patch.dict(os.environ,env,clear=True),patch('psycopg.connect') as connect,contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(install.main(),1);connect.assert_not_called()
    def failure(self,commit=False):
        con=MagicMock();output=io.StringIO()
        if commit:con.commit.side_effect=RuntimeError('fixture-secret')
        with patch.object(sys,'argv',['install',install.FLAG]),patch.dict(os.environ,self.env(),clear=True),patch('psycopg.connect',return_value=con) as connect,patch.object(install.common,'checked_group') as execute,patch.object(install.common,'metadata',side_effect=[{}, {}, {'drift':True}]),patch.object(install,'verify'),contextlib.redirect_stdout(output):
            self.assertEqual(install.main(),1)
        self.assertEqual(execute.call_count,1);self.assertEqual(connect.call_count,1);self.assertEqual(con.commit.call_count,1)
        self.assertIn('STATE_UNCONFIRMED_DO_NOT_RETRY',output.getvalue());self.assertNotIn('fixture-secret',output.getvalue())
    def test_uncertain_commit_never_retried(self):self.failure(commit=True)
    def test_postcommit_drift_never_retried(self):self.failure()


if __name__=='__main__':unittest.main()
