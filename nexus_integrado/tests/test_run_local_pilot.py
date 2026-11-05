"""Local launcher: preserve process boundaries and keep secrets out of output."""
import contextlib
import io
import json
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch


SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
sys.path.insert(0, str(SCRIPTS))
import run_local_pilot as launcher


class LocalPilotLauncherTests(unittest.TestCase):
    def _invoke(self, args, *, ok=True, private=None, inherited=None):
        private = private or {"NEXUS_GOOGLE_CLIENT_SECRET": "secret-sentinel"}
        output = io.StringIO()
        report = {"ok": ok, "checks": {"local_runtime": ok},
                  "missing_settings": [], "blocked_flags": [],
                  "network_attempted": False, "database_attempted": False}
        with patch.object(launcher, "load_private_environment", return_value=private), \
             patch.object(launcher, "check_environment", return_value=report), \
             patch.dict(launcher.os.environ, inherited or {}, clear=True), \
             patch.object(launcher.subprocess, "run", return_value=subprocess.CompletedProcess([], 0)) as run, \
             contextlib.redirect_stdout(output):
            code = launcher.main(["--config", "/private/owner/secret.json", *args])
        return code, output.getvalue(), run

    def test_default_and_explicit_check_never_spawn(self):
        for args in ([], ["--check"]):
            with self.subTest(args=args):
                code, output, run = self._invoke(args)
                self.assertEqual(code, 0)
                run.assert_not_called()
                self.assertEqual(json.loads(output)["mode"], "check")
                self.assertNotIn("secret-sentinel", output)
                self.assertNotIn("/private/owner", output)

    def test_failed_preflight_prevents_explicit_run(self):
        code, _, run = self._invoke(["--run"], ok=False)
        self.assertEqual(code, 2)
        run.assert_not_called()

    def test_run_uses_fixed_process_and_strips_ambient_authority(self):
        code, output, run = self._invoke(["--run"], inherited={
            "PATH": "/usr/bin", "HOME": "/home/person", "LANG": "C.UTF-8",
            "GUNICORN_CMD_ARGS": "--bind 0.0.0.0:80 --workers 10 --preload",
            "PYTHONPATH": "/malicious/python", "PYTHONSTARTUP": "/bad.py",
            "HTTP_PROXY": "http://bad.proxy", "HTTPS_PROXY": "http://bad.proxy",
            "LD_PRELOAD": "/bad.so", "PGPASSWORD": "database-secret",
            "NEXUS_GOOGLE_ENROLLMENT_ADMIN_DSN": "postgres://admin-secret",
            "NEXUS_SERVICE_CONFIG_APPROVER_POSTGRES_DSN": "postgres://approver-secret",
            "NEXUS_META_FAMILY_SEND_APPROVED": "1",
            "NEXUS_GOOGLE_CLIENT_SECRET": "stale-secret",
        })
        self.assertEqual(code, 0)
        args, kwargs = run.call_args
        command = args[0]
        self.assertEqual(command[:4], [sys.executable, "-I", "-m", "gunicorn"])
        for option, expected in (("--bind", "127.0.0.1:8765"),
                                 ("--workers", "1"), ("--threads", "2"),
                                 ("--worker-class", "gthread"),
                                 ("--forwarded-allow-ips", "127.0.0.1")):
            self.assertEqual(command[command.index(option) + 1], expected)
        self.assertNotIn("--preload", command)
        self.assertIn("--no-control-socket", command)
        self.assertEqual(command[-1], "nexus_adaptacao.operator_supervisor_wsgi:application")
        self.assertEqual(kwargs["cwd"], str(launcher.ROOT))
        self.assertEqual(kwargs["env"], {
            "PATH": "/usr/bin", "HOME": "/home/person", "LANG": "C.UTF-8",
            "NEXUS_GOOGLE_CLIENT_SECRET": "secret-sentinel",
        })
        self.assertTrue(kwargs["close_fds"])
        self.assertNotIn("shell", kwargs)
        self.assertNotIn("secret-sentinel", output)
        self.assertNotIn("/home/person", output)

    def test_private_admin_settings_rejected_even_if_preflight_is_misconfigured(self):
        for setting in ("NEXUS_GOOGLE_ENROLLMENT_ADMIN_DSN",
                        "NEXUS_SERVICE_CONFIG_APPROVER_POSTGRES_DSN"):
            with self.subTest(setting=setting):
                code, output, run = self._invoke(["--run"], private={setting: "secret-sentinel"})
                self.assertEqual(code, 2)
                run.assert_not_called()
                self.assertNotIn("secret-sentinel", output)

    def test_configuration_exception_does_not_print_details(self):
        output = io.StringIO()
        with patch.object(launcher, "load_private_environment",
                          side_effect=launcher.PrivateEnvironmentError("secret-sentinel /private/path")), \
             patch.object(launcher.subprocess, "run") as run, \
             contextlib.redirect_stdout(output):
            code = launcher.main(["--config", "/private/owner/secret.json", "--run"])
        self.assertEqual(code, 2)
        run.assert_not_called()
        self.assertNotIn("secret-sentinel", output.getvalue())
        self.assertNotIn("/private", output.getvalue())

    def test_unexpected_arguments_do_not_echo_values(self):
        output = io.StringIO()
        with contextlib.redirect_stderr(output), self.assertRaises(SystemExit) as stopped:
            launcher.main(["--config", "/private/file", "--token", "secret-sentinel"])
        self.assertEqual(stopped.exception.code, 2)
        self.assertEqual(output.getvalue(), "invalid_arguments: use --help\n")

    def test_check_and_run_are_mutually_exclusive(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as stopped:
            launcher.main(["--config", "/private/file", "--check", "--run"])
        self.assertEqual(stopped.exception.code, 2)

    def test_launch_error_is_redacted(self):
        output = io.StringIO()
        with patch.object(launcher, "load_private_environment", return_value={}), \
             patch.object(launcher, "check_environment", return_value={"ok": True}), \
             patch.object(launcher.subprocess, "run", side_effect=OSError("private-path-secret")), \
             contextlib.redirect_stdout(output):
            code = launcher.main(["--config", "/private/file", "--run"])
        self.assertEqual(code, 3)
        self.assertNotIn("private-path-secret", output.getvalue())
        self.assertIn("host_launch_failed", output.getvalue())


if __name__ == "__main__":
    unittest.main()
