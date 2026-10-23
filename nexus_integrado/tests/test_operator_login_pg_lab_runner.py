"""Dedicated runner guards, offline only: never run the real lab main."""
import importlib.util
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

SCRIPT=Path(__file__).resolve().parents[1]/'scripts'/'run_operator_login_pg_lab.py'
spec=importlib.util.spec_from_file_location('operator_pg_runner_under_test',SCRIPT)
runner=importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)


class OperatorRunnerGuardTests(unittest.TestCase):
    def test_existing_environment_guard_preserved_byte_for_byte(self):
        original=(SCRIPT.parent/'run_oauth_pg_lab.py').read_text()
        def section(text):return text.split('def validate_environment',1)[1].split('def child_environment',1)[0]
        self.assertEqual(section(original),section(SCRIPT.read_text()))

    def test_operator_only_opt_in_and_no_external_dsn(self):
        env=runner.child_environment({'fixture':'value'},Path('/tmp/pg-local-lab'))
        self.assertEqual('local-synthetic-operator-login-only',env['NEXUS_PG_OPERATOR_LOGIN_TESTS'])
        self.assertEqual('local-synthetic-only',env['NEXUS_PG_REAL_TESTS'])
        self.assertNotIn('NEXUS_PG_OIDC_TESTS',env)
        self.assertFalse(any(k.startswith('PG') for k in env))

    def test_offline_baseline_exact_selection_and_real_suite_separate(self):
        self.assertEqual(20,len(runner.OFFLINE_MODULES))
        self.assertFalse(any(x.endswith('_real') for x in runner.OFFLINE_MODULES))
        self.assertEqual(('test_google_operator_login_pg_real',),runner.PG_MODULES)
        self.assertIn('test_google_operator_login_pg_real_guard',runner.OFFLINE_MODULES)

    def suite_code(self,modules,expected):
        with patch.object(runner,'command') as cmd:
            runner.execute_tests({},modules,expected)
        argv=cmd.call_args.args[0]
        self.assertEqual([sys.executable,'-c'],argv[:2])
        self.assertFalse(cmd.call_args.kwargs['require_success'])
        return argv[2]

    def test_generated_offline_runner_requires_329_no_skips(self):
        code=self.suite_code(runner.OFFLINE_MODULES,329)
        compile(code,'<offline-runner>','exec')
        self.assertIn('result.testsRun == 329',code)
        self.assertIn('result.wasSuccessful() and not result.skipped',code)

    def test_generated_pg_runner_requires_12_no_skips(self):
        code=self.suite_code(runner.PG_MODULES,12)
        compile(code,'<pg-runner>','exec')
        self.assertIn('result.testsRun == 12',code)
        self.assertIn('result.wasSuccessful() and not result.skipped',code)

    def test_main_rejects_environment_before_commands(self):
        with patch.object(runner,'validate_environment',side_effect=RuntimeError('Denied')),patch.object(runner,'command') as command:
            with self.assertRaises(RuntimeError):runner.main()
            command.assert_not_called()

    def test_offline_failure_prevents_initdb(self):
        with patch.object(runner,'validate_environment',return_value=Path('/tmp/pg-local-lab')),patch.object(runner,'execute_tests',return_value=subprocess.CompletedProcess([],1,'','')) as tests,patch.object(runner,'command') as command:
            with self.assertRaisesRegex(RuntimeError,'Offline baseline'):runner.main()
            self.assertEqual(runner.OFFLINE_MODULES,tests.call_args.args[1])
            command.assert_not_called()

    def test_workflow_is_manual_single_linux_job_no_retry_upload_or_secret(self):
        text=(SCRIPT.parents[2]/'.github/workflows/nexus-offline.yml').read_text()
        self.assertIn('on:\n  workflow_dispatch:\n',text)
        self.assertIn("github.run_attempt == 1",text)
        self.assertIn("github.ref == 'refs/heads/test/skynet-google-operator-login-20261023'",text)
        self.assertEqual(1,text.count('runs-on: ubuntu-24.04'))
        self.assertIn('timeout-minutes: 15',text)
        for denied in ('push:', 'pull_request:', 'schedule:', 'matrix:', 'secrets.', 'upload-artifact', 'continue-on-error:'):
            self.assertNotIn(denied,text)


if __name__=='__main__':unittest.main()
