import contextlib
import io
import os
from pathlib import Path
import stat
import subprocess
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import rehearse_connected_test_acl_rollback as runner

class ExecutionBoundary(unittest.TestCase):
    def config(self):
        return dict(host=runner.HOST,port='5432',dbname='nexus_whatsapp_inbox_teste',user='nexus_inbox_teste',password='fixture-secret:only')
    def test_no_authorization_has_zero_subprocesses(self):
        out=io.StringIO()
        with patch.object(sys,'argv',['rehearsal']),patch.object(runner.subprocess,'run') as child,contextlib.redirect_stdout(out):
            self.assertEqual(runner.main(),1)
            child.assert_not_called()
        self.assertNotIn('fixture-secret',out.getvalue())
    def test_wrong_service_has_zero_subprocesses(self):
        with patch.object(sys,'argv',['rehearsal',runner.FLAG]),patch.dict(os.environ,{'RENDER_SERVICE_ID':'wrong'}),patch.object(runner.subprocess,'run') as child,contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(runner.main(),1)
            child.assert_not_called()
    def test_wrong_host_rejected_without_subprocess(self):
        with patch.object(runner.subprocess,'run') as child,self.assertRaises(PermissionError):
            runner.execute(dict(self.config(),host='foreign.example'),'/fixture/psql',runner.load_bundle())
        child.assert_not_called()
    def test_secret_not_in_argv_or_environment_and_passfile_deleted(self):
        paths=[]
        def child(args,**kw):
            self.assertNotIn('fixture-secret',str(args))
            self.assertNotIn('PGPASSWORD',kw['env'])
            self.assertEqual(kw['env']['PGREQUIREAUTH'],'scram-sha-256')
            self.assertEqual(kw['env']['PGSSLMODE'],'require')
            self.assertFalse(any(k.startswith(('PILOT_','NEXUS_')) for k in kw['env']))
            p=Path(kw['env']['PGPASSFILE']);paths.append(p)
            self.assertEqual(stat.S_IMODE(p.stat().st_mode),0o600)
            return subprocess.CompletedProcess(args,0,'psql (PostgreSQL) 18.7\n' if '--version' in args else runner.SUCCESS+'\n','')
        with patch.object(runner.subprocess,'run',side_effect=child):
            self.assertTrue(runner.execute(self.config(),'/fixture/psql',runner.load_bundle()))
        self.assertTrue(all(not p.exists() for p in paths))
    def test_child_failure_does_not_retry_or_forward_secret(self):
        out=io.StringIO()
        calls=[subprocess.CompletedProcess([],0,'psql (PostgreSQL) 18.7\n',''),subprocess.CompletedProcess([],1,'','fixture-secret:only')]
        with patch.object(sys,'argv',['rehearsal',runner.FLAG]),patch.dict(os.environ,{'RENDER_SERVICE_ID':runner.SERVICE,'PILOT_DATABASE_ADMIN_DSN':'fixture'}),patch.object(runner.shutil,'which',return_value='/fixture/psql'),patch('psycopg.conninfo.conninfo_to_dict',return_value=self.config()),patch.object(runner.subprocess,'run',side_effect=calls) as child,contextlib.redirect_stdout(out):
            self.assertEqual(runner.main(),1)
            self.assertEqual(child.call_count,2)
        self.assertNotIn('fixture-secret',out.getvalue())
        self.assertIn('NOT_VERIFIED_NO_RETRY',out.getvalue())
    def test_bundle_pinned_and_has_no_commit_path(self):
        text=runner.load_bundle()
        self.assertNotIn('\nCOMMIT;',text)
        self.assertEqual(text.count('\nBEGIN;'),1)
        self.assertIn('CONNECTED_REHEARSAL_ROLLBACK_VERIFIED',text)

if __name__=='__main__':unittest.main()
