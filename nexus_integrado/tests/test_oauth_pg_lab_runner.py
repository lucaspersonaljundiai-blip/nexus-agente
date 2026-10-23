"""Runner safety guards only. No PostgreSQL process/socket/network is started."""
import importlib.util
import os
from pathlib import Path
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[1]/'scripts'/'run_oauth_pg_lab.py'
spec = importlib.util.spec_from_file_location('oauth_pg_lab_runner_under_test',SCRIPT)
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)


class RunnerGuardTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='nxpg-')
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.uid = self.root.stat().st_uid
        self.env = {'GITHUB_ACTIONS':'true','RUNNER_ENVIRONMENT':'github-hosted',
                    'RUNNER_OS':'Linux','RUNNER_TEMP':str(self.root)}

    def validate(self, **changes):
        return runner.validate_environment(self.env | changes, uid=self.uid, temp_path=self.root.resolve())

    def test_non_root_owned_fresh_runner_directory(self):
        self.assertEqual(self.root/'pg-local-lab',self.validate())

    def test_root_rejected(self):
        with self.assertRaises(RuntimeError):
            runner.validate_environment(self.env,uid=0,temp_path=self.root)

    def test_not_github_hosted_linux_rejected(self):
        for field,value in [('GITHUB_ACTIONS','false'),('RUNNER_ENVIRONMENT','self-hosted'),('RUNNER_OS','Windows')]:
            with self.subTest(field=field), self.assertRaises(RuntimeError):
                self.validate(**{field:value})

    def test_dsn_ambient_libpq_overrides_rejected(self):
        for name in ('PGHOST','PGPORT','PGDATABASE','PGUSER','PGPASSWORD','PGSERVICE',
                     'PGSERVICEFILE','PGOPTIONS','NEXUS_PG_TEST_ROOT','NEXUS_PG_REAL_TESTS'):
            with self.subTest(name=name), self.assertRaises(RuntimeError):
                self.validate(**{name:'synthetic-untrusted'})

    def test_existing_lab_refused_not_deleted(self):
        lab = self.root/'pg-local-lab';lab.mkdir();(lab/'keep').write_text('preserve')
        with self.assertRaises(RuntimeError):
            self.validate()
        self.assertEqual('preserve',(lab/'keep').read_text())

    def test_dangling_lab_symlink_refused(self):
        (self.root/'pg-local-lab').symlink_to(self.root/'absent')
        with self.assertRaises(RuntimeError):
            self.validate()

    def test_temp_symlink_refused(self):
        link=self.root/'link';link.symlink_to(self.root,target_is_directory=True)
        with self.assertRaises(RuntimeError):
            self.validate(RUNNER_TEMP=str(link))

    def test_symlink_ancestor_and_dotdot_refused(self):
        actual=self.root/'actual'; actual.mkdir(); child=actual/'child';child.mkdir()
        link=self.root/'alias';link.symlink_to(actual,target_is_directory=True)
        for raw in (str(link/'child'), str(child/'..')):
            with self.subTest(raw=raw),self.assertRaises(RuntimeError):
                runner.validate_environment(self.env|{'RUNNER_TEMP':raw},uid=self.uid,
                                            temp_path=Path(raw).resolve())

    def test_relative_missing_and_unowned_temp_rejected(self):
        for value in ('relative','',str(self.root/'missing')):
            with self.subTest(value=value),self.assertRaises(RuntimeError):
                self.validate(RUNNER_TEMP=value)
        with self.assertRaises(RuntimeError):
            runner.validate_environment(self.env,uid=self.uid+1,temp_path=self.root)

    def test_arbitrary_executable_rejected(self):
        for name in ('sh','bash','../psql','/bin/echo'):
            with self.assertRaises(ValueError):
                runner.pg_command(name)

    def test_child_environment_sets_only_fixed_test_database_inputs(self):
        env=runner.child_environment(self.env,self.root/'pg-local-lab')
        self.assertEqual('local-synthetic-only',env['NEXUS_PG_REAL_TESTS'])
        self.assertFalse(any(k.startswith('PG') for k in env))

    def test_no_shell_and_bounded_command(self):
        with patch.object(runner.subprocess,'run',return_value=SimpleNamespace()) as mocked:
            runner.command(runner.pg_command('postgres','--version'),self.env)
        _,kw=mocked.call_args
        self.assertNotIn('shell',kw)
        self.assertEqual(240,kw['timeout'])
        self.assertTrue(kw['capture_output'])

    def test_suite_requires_exact_count_and_no_skips(self):
        with patch.object(runner,'command',return_value=SimpleNamespace()) as mocked:
            runner.execute_tests(self.env)
        argv=mocked.call_args.args[0]
        self.assertIn('result.testsRun == 158',argv[2])
        self.assertIn('not result.skipped',argv[2])
        self.assertIn('test_google_oauth_pg_real',argv[2])

    def simulate_main(self, fail_at=None):
        binaries=self.root/'binaries';binaries.mkdir()
        for name in ('postgres','initdb','pg_ctl','createdb','psql'):
            p=binaries/name;p.write_text('fixture not executable content');p.chmod(0o700)
        calls=[]
        def command(argv,env,**kwargs):
            calls.append(argv)
            if '--version' in argv:return SimpleNamespace(stdout='postgres (PostgreSQL) 16.15',stderr='')
            if Path(argv[0]).name=='initdb':
                data=self.root/'pg-local-lab'/'data';data.mkdir();(data/'postgresql.conf').write_text('')
            if fail_at and fail_at in argv:raise RuntimeError('synthetic-process-failure')
            return SimpleNamespace(stdout='',stderr='')
        with patch.dict(os.environ,self.env,clear=True),patch.object(runner,'PG_BIN',binaries), \
                patch.object(runner,'command',side_effect=command), \
                patch.object(runner,'execute_tests',return_value=SimpleNamespace(stdout='fixture',stderr='',returncode=0)):
            if fail_at:
                with self.assertRaises(RuntimeError):runner.main()
            else:runner.main()
        return calls

    def test_full_command_plan_has_unix_only_configuration_and_cleanup(self):
        calls=self.simulate_main()
        config=(self.root/'pg-local-lab'/'data'/'postgresql.conf').read_text()
        self.assertIn("listen_addresses = ''",config)
        self.assertIn('unix_socket_permissions = 0700',config)
        self.assertIn('stop',calls[-1])
        self.assertEqual('nexus-oauth-local-lab-v1',(self.root/'pg-local-lab'/'LOCAL_SYNTHETIC_ONLY').read_text().strip())

    def test_failed_start_still_attempts_stop(self):
        calls=self.simulate_main('start')
        self.assertIn('stop',calls[-1])

    def test_workflow_manual_only_and_minimum_permissions(self):
        text=(SCRIPT.parents[2]/'.github/workflows/nexus-offline.yml').read_text()
        self.assertIn('workflow_dispatch:',text)
        for forbidden in ('  push:', '  pull_request:', 'pull_request_target:', 'secrets.', 'sudo ', 'systemctl ', 'apt-get ', 'ubuntu-latest'):
            self.assertNotIn(forbidden,text)
        self.assertIn("startsWith(github.ref, 'refs/heads/')",text)
        self.assertIn('test_oauth_pg_lab_runner -v',text)
        self.assertIn('contents: read',text)
        self.assertIn('persist-credentials: false',text)
        self.assertIn('runs-on: ubuntu-24.04',text)
        self.assertIn('timeout-minutes: 15',text)


if __name__=='__main__':unittest.main()
