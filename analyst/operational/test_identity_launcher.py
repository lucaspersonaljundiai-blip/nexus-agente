"""Only fake public files and mocked child spawn; never reads runtime secrets."""
import contextlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from analyst.operational import identity_launcher as launcher
TEST_PUBLIC = bytes.fromhex('d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a')

FIXTURE = b'Bearer PUBLIC-FAKE-FIXTURE'


class LauncherTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.secret = self.root/'fake-secret'
        self.secret.write_bytes(FIXTURE+b'\n')
        self.policy = self.root/'public.json'
        self.policy.write_text(json.dumps(dict(audience='fixture-service',
            account_login='fixture-user',account_id=42,public_key_hex=TEST_PUBLIC.hex(),
            capability_kind='github_user')))

    def launch(self):
        return launcher.launch(enabled=True,policy_path=self.policy,
                               secret_file=self.secret,port='8080')

    def test_pipe_only_no_environment_copy_and_all_parent_fds_closed(self):
        seen=[]
        def spawn(args,**kw):
            self.assertNotIn(FIXTURE.decode(),str(args))
            self.assertNotIn(str(self.secret),args)
            self.assertEqual(kw['env'],{'PORT':'8080','PYTHONDONTWRITEBYTECODE':'1'})
            self.assertTrue(kw['close_fds'])
            self.assertEqual(kw['stdout'],launcher.subprocess.DEVNULL)
            self.assertEqual(kw['stderr'],launcher.subprocess.DEVNULL)
            fd=kw['pass_fds'][0]
            seen.append(fd)
            self.assertEqual(args[-1],str(fd))
            self.assertEqual(os.read(fd,4096),FIXTURE)
            self.assertEqual(os.read(fd,1),b'')
            return Mock(wait=Mock(return_value=0))
        with patch.object(launcher.subprocess,'Popen',side_effect=spawn):
            self.assertEqual(self.launch(),0)
        with self.assertRaises(OSError):
            os.fstat(seen[0])

    def test_bad_file_or_policy_never_spawns_or_logs_content(self):
        with patch.object(launcher.subprocess,'Popen') as spawn:
            for data in (b'',b'Bearer x\r\nSECRET',b'x'*4097,b'Bearer x\n\n'):
                self.secret.write_bytes(data)
                self.assertEqual(self.launch(),1)
            self.secret.unlink()
            self.secret.symlink_to(self.policy)
            self.assertEqual(self.launch(),1)
            self.policy.write_text('{"capability_kind":"installation"}')
            with patch.object(launcher,'read_designated') as read:
                self.assertEqual(self.launch(),1)
                read.assert_not_called()
            spawn.assert_not_called()
        out=io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(launcher.main(['--unknown=PRIVATE-SENTINEL']),1)
        self.assertEqual(json.loads(out.getvalue()),
                         {'status':'launcher_failed','reason':'invalid_arguments'})

    def test_diagnostics_are_fixed_labels_and_never_secret_or_exception(self):
        def run():
            out=io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(launcher.main(['--enable','--host-policy',str(self.policy),
                                               '--secret-file',str(self.secret)]),1)
            self.assertNotIn('PRIVATE-SENTINEL',out.getvalue())
            self.assertNotIn(str(self.root),out.getvalue())
            return json.loads(out.getvalue())['reason']
        with patch.object(launcher.subprocess,'Popen') as spawn:
            self.secret.write_bytes(b'PRIVATE-SENTINEL')
            self.assertEqual(run(),'secret_file_invalid')
            self.secret.unlink()
            self.assertEqual(run(),'secret_file_missing')
            self.secret.symlink_to(self.policy)
            self.assertEqual(run(),'secret_file_symlink')
            self.policy.write_text('{PRIVATE-SENTINEL')
            self.assertEqual(run(),'public_policy_invalid')
            spawn.assert_not_called()
        reasons=[]
        with patch.object(launcher.subprocess,'Popen',side_effect=OSError('PRIVATE-SENTINEL')):
            self.assertEqual(launcher.launch(diagnostic=reasons.append),1)
        self.assertEqual(reasons,['child_spawn_failed'])

    def test_default_off_never_reads_designated_file_and_spawn_failure_closes_pipe(self):
        with patch.object(launcher,'read_designated') as read, \
             patch.object(launcher.subprocess,'Popen',return_value=Mock(wait=lambda **kw:0)) as spawn:
            self.assertEqual(launcher.launch(secret_file=self.secret),0)
            read.assert_not_called()
            self.assertEqual(spawn.call_args.kwargs['pass_fds'],())
            self.assertNotIn('--enable',spawn.call_args.args[0])
        seen=[]
        def fail(args,**kw):
            seen.extend(kw['pass_fds'])
            raise OSError('DO-NOT-PRINT')
        with patch.object(launcher.subprocess,'Popen',side_effect=fail):
            self.assertEqual(self.launch(),1)
        with self.assertRaises(OSError):
            os.fstat(seen[0])

    def test_render_projection_is_explicit_and_confined(self):
        root=self.root/'mount'
        root.mkdir()
        version=root/'version'
        version.mkdir()
        name='capability'
        (version/name).write_bytes(FIXTURE)
        (root/'..data').symlink_to('version',target_is_directory=True)
        (root/name).symlink_to('..data/'+name)
        self.assertEqual(launcher._read_beneath(str(root),name),FIXTURE)
        with self.assertRaises(OSError):
            launcher.read_designated(root/name)
        with self.assertRaises(ValueError):
            launcher.read_render_designated(root/name)
        (root/name).unlink()
        (root/name).symlink_to(version/name)
        self.assertEqual(launcher._read_beneath(str(root),name),FIXTURE)
        (root/name).unlink()
        (root/name).symlink_to('../'+name)
        with self.assertRaises(ValueError):
            launcher._read_beneath(str(root),name)
        (root/name).unlink()
        (root/name).symlink_to(self.secret)
        with self.assertRaises(ValueError):
            launcher._read_beneath(str(root),name)

    def test_render_projection_rejects_loop_nonfile_and_leaf_switch(self):
        root=self.root/'mount'
        root.mkdir()
        name='capability'
        (root/name).symlink_to(name)
        with self.assertRaises(OSError):
            launcher._read_beneath(str(root),name)
        (root/name).unlink()
        (root/name).mkdir()
        with self.assertRaises(ValueError):
            launcher._read_beneath(str(root),name)
        (root/name).rmdir()
        (root/name).symlink_to('different-name')
        with self.assertRaises(ValueError):
            launcher._read_beneath(str(root),name)

    def test_wait_failure_and_sigterm_stop_and_reap_child(self):
        child=Mock()
        child.poll.return_value=None
        child.wait.side_effect=[OSError('PRIVATE'),launcher.subprocess.TimeoutExpired('private',5),0]
        with patch.object(launcher.subprocess,'Popen',return_value=child):
            self.assertEqual(launcher.launch(),1)
        child.terminate.assert_called_once()
        child.kill.assert_called_once()
        self.assertEqual(child.wait.call_args.kwargs,{'timeout':5})
        child=Mock()
        child.poll.return_value=None
        calls=[]
        def interrupted(**kwargs):
            calls.append(kwargs)
            if kwargs == {'timeout':0.25}:
                launcher.signal.getsignal(launcher.signal.SIGTERM)(launcher.signal.SIGTERM,None)
            return 0
        child.wait.side_effect=interrupted
        original=launcher.signal.getsignal(launcher.signal.SIGTERM)
        with patch.object(launcher.subprocess,'Popen',return_value=child):
            self.assertEqual(launcher.launch(),1)
        child.terminate.assert_called_once()
        self.assertEqual(calls,[{'timeout':0.25}, {'timeout':5}])
        self.assertEqual(launcher.signal.getsignal(launcher.signal.SIGTERM),original)
        # Signal inside Popen and another during cleanup cannot discard the handle.
        child=Mock()
        child.poll.return_value=None
        def during_spawn(*args,**kwargs):
            launcher.signal.getsignal(launcher.signal.SIGTERM)(launcher.signal.SIGTERM,None)
            return child
        def during_cleanup(**kwargs):
            launcher.signal.getsignal(launcher.signal.SIGTERM)(launcher.signal.SIGTERM,None)
            return 0
        child.wait.side_effect=during_cleanup
        with patch.object(launcher.subprocess,'Popen',side_effect=during_spawn):
            self.assertEqual(launcher.launch(),1)
        child.terminate.assert_called_once()
        child.wait.assert_called_once_with(timeout=5)


if __name__ == '__main__':
    unittest.main()

