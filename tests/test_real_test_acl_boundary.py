import base64
import contextlib
import io
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import MagicMock,patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import apply_real_test_runtime_acl as a


class RealACLBoundary(unittest.TestCase):
    def env(self):
        return dict(RENDER_SERVICE_ID=a.scope.SERVICE,
            PILOT_DATABASE_ADMIN_DSN='host=dpg-dbqggalbedkc73dhkn30-a dbname=nexus_whatsapp_inbox_teste user=nexus_inbox_teste password=fixture-secret',
            PILOT_BROWSER_ENCRYPTION_KEY_B64=base64.b64encode(b'e'*32).decode(),
            PILOT_BROWSER_INDEX_KEY_B64=base64.b64encode(b'i'*32).decode())

    def test_no_explicit_flag_never_connects(self):
        with patch.object(sys,'argv',['apply']),patch('psycopg.connect') as connect,contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(a.main(),1);connect.assert_not_called()

    def test_wrong_service_never_connects(self):
        with patch.object(sys,'argv',['apply',a.FLAG]),patch.dict(os.environ,{'RENDER_SERVICE_ID':'wrong'}),patch('psycopg.connect') as connect,contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(a.main(),1);connect.assert_not_called()

    def test_wrong_database_never_connects(self):
        env=self.env();env['PILOT_DATABASE_ADMIN_DSN']='host=foreign dbname=production user=other password=fixture-secret'
        with patch.object(sys,'argv',['apply',a.FLAG]),patch.dict(os.environ,env,clear=True),patch('psycopg.connect') as connect,contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(a.main(),1);connect.assert_not_called()

    def run_failure(self,*,commit_error=False,verify_error=False):
        con=MagicMock();cur=con.cursor.return_value.__enter__.return_value
        cur.fetchone.return_value=(True,)
        if commit_error:con.commit.side_effect=RuntimeError('fixture-secret')
        postimage={'fixture':'catalog'}
        output=io.StringIO()
        with patch.object(sys,'argv',['apply',a.FLAG]),patch.dict(os.environ,self.env(),clear=True),patch('psycopg.connect',return_value=con) as connect,patch.object(a,'apply_in_transaction',return_value=(postimage,{})) as apply,patch.object(a,'metadata',return_value={} if verify_error else postimage),contextlib.redirect_stdout(output):
            code=a.main()
        self.assertEqual(code,1)
        self.assertEqual(connect.call_count,1)
        self.assertEqual(apply.call_count,1)
        self.assertEqual(con.commit.call_count,1)
        self.assertIn('STATE_UNCONFIRMED_DO_NOT_RETRY',output.getvalue())
        self.assertNotIn('fixture-secret',output.getvalue())
        con.close.assert_called_once()

    def test_commit_exception_is_uncertain_without_retry(self):self.run_failure(commit_error=True)
    def test_postcommit_drift_is_uncertain_without_retry(self):self.run_failure(verify_error=True)

    def test_later_sql_after_final_guard_is_rejected(self):
        source=(a.scope.ROOT/a.scope.ACL_PATH).read_text().replace('\nROLLBACK;\n','\nROLLBACK;\n',1)
        source=source.rstrip()[:-len('ROLLBACK;')]+'GRANT ALL ON public.nexus_family_pilot_audit TO PUBLIC;\nROLLBACK;'
        with self.assertRaises(PermissionError):a.compile_guard_groups(source,dict(approved_clinic_id='clinic',approved_run_id='fixture',approved_group_hex='ab'*32))


if __name__=='__main__':unittest.main()
