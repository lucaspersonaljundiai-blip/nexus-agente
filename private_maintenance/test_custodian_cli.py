import contextlib
import io
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch
import custodian_cli as cli


class CustodianCLI(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'manifest.json'
        self.manifest = dict(run_id='run-fixture', custodian_nonce='a'*64,
            approved_by='fixture-review', code_hash=cli.implementation_digest(),
            deployment_ref='fixture-deployment',
            python_executable=str(Path(cli.sys.executable).resolve()))
        self.write()
    def write(self):
        self.path.write_text(json.dumps(self.manifest)); self.path.chmod(0o600)
    def test_private_manifest_exact(self):
        self.assertEqual(cli.load_manifest(self.path), self.manifest)
    def test_world_readable_denied(self):
        self.path.chmod(0o644)
        with self.assertRaises(PermissionError): cli.load_manifest(self.path)
    def test_symlink_denied(self):
        other=self.path.parent/'link';other.symlink_to(self.path)
        with self.assertRaises(OSError): cli.load_manifest(other)
    def test_digest_and_process_executable_exact(self):
        for key in ('code_hash','python_executable'):
            with self.subTest(key=key):
                old=self.manifest[key];self.manifest[key]='wrong';self.write()
                with self.assertRaises(PermissionError): cli.load_manifest(self.path)
                self.manifest[key]=old
    def test_duplicate_json_denied(self):
        self.path.write_text('{"run_id":"a","run_id":"b"}')
        with self.assertRaises(ValueError): cli.load_manifest(self.path)
    def test_local_second_custodian_denied(self):
        with cli.exclusive_process(self.path):
            with self.assertRaises(BlockingIOError):
                with cli.exclusive_process(self.path): pass
        with cli.exclusive_process(self.path): pass
    def test_cli_default_readonly_and_sanitizes_errors(self):
        with patch.object(cli,'execute',return_value={'status':'READ_ONLY_BINDINGS_VALIDATED_NOT_READY'}) as call,contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(cli.main(['--manifest',str(self.path)]),0)
            self.assertFalse(call.call_args.kwargs['run'])
        with patch.object(cli,'execute',side_effect=RuntimeError('secret-value')),contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(cli.main(['--manifest',str(self.path),'--run']),2)
            self.assertNotIn('secret-value',output.getvalue())
    def test_real_entry_composition_readonly_and_run(self):
        env={'NEXUS_GOOGLE_CLIENT_ID':'fake-client'}
        for run in (False,True):
            wiring=Mock();cur=Mock();cur.fetchone.return_value=('on',)
            conn=Mock();conn.cursor.return_value.__enter__=Mock(return_value=cur)
            conn.cursor.return_value.__exit__=Mock(return_value=False)
            wiring._connection.return_value.__enter__=Mock(return_value=conn)
            wiring._connection.return_value.__exit__=Mock(return_value=False)
            wiring.run.return_value={'status':'FINITE_RUN_ENDED'}
            with patch.object(cli.common,'configuration',return_value=('fake-dsn','private',{'clinic_id':'fixture'})),patch.object(cli.common.fixed,'payload_from_env',return_value={'clinic_id':'fixture'}),patch.object(cli.common,'dependencies',return_value=(object(),object(),object())) as deps,patch.object(cli.common,'connect_private') as connect,patch.object(cli,'PrivateRuntimeWiring',return_value=wiring):
                result=cli.execute(self.manifest,run=run,env=env)
                deps.call_args.args[2]()
                connect.assert_called_once_with('fake-dsn',readonly=not run)
                if run:
                    wiring.run.assert_called_once_with(enabled=True)
                    wiring._capture.assert_not_called()
                else:
                    wiring.run.assert_not_called()
                    self.assertEqual(wiring._capture.call_args.kwargs,{'observe':True,'readonly':True})
                    self.assertEqual(result['status'],'READ_ONLY_BINDINGS_VALIDATED_NOT_READY')
    def test_worker_thread_denied_before_configuration(self):
        errors=[]
        def call():
            try: cli.execute(self.manifest,run=True,env={})
            except Exception as e: errors.append(type(e))
        t=threading.Thread(target=call);t.start();t.join()
        self.assertEqual(errors,[PermissionError])

if __name__=='__main__': unittest.main()
