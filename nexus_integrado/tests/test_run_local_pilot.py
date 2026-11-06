"""Local launcher: preserve process boundaries and keep secrets out of output."""
import contextlib
from datetime import datetime, timedelta, timezone
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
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


@unittest.skipUnless(sys.platform.startswith("linux"), "The launcher requires Linux/WSL")
class LocalhostTLSTests(unittest.TestCase):
    def setUp(self):
        from cryptography.hazmat.primitives.asymmetric import ec
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.config = self.folder / "pilot.json"
        self.config.write_text(json.dumps({"NEXUS_GOOGLE_ORIGIN": "https://localhost"}))
        self.config.chmod(0o600)
        self.keyfile = self.folder / "localhost-key.pem"
        self.certfile = self.folder / "localhost-cert.pem"
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.issue()

    def issue(self, *, dns="localhost", expired=False):
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.x509.oid import NameOID
        now = datetime.now(timezone.utc)
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, dns)])
        leaf = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
                .public_key(self.key.public_key()).serial_number(1)
                .not_valid_before(now - timedelta(days=2))
                .not_valid_after(now + timedelta(days=-1 if expired else 1))
                .add_extension(x509.SubjectAlternativeName([x509.DNSName(dns)]), critical=False)
                .sign(self.key, hashes.SHA256()))
        self.certfile.write_bytes(leaf.public_bytes(serialization.Encoding.PEM))
        self.certfile.chmod(0o644)
        self.keyfile.write_bytes(self.key.private_bytes(serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
        self.keyfile.chmod(0o600)

    def invoke(self, *args):
        output = io.StringIO()
        def fake_launch(command, **kwargs):
            cert, key = kwargs["pass_fds"]
            self.assertEqual(os.fstat(cert).st_ino, self.certfile.stat().st_ino)
            self.assertEqual(os.fstat(key).st_ino, self.keyfile.stat().st_ino)
            for option, expected in (("--bind", "127.0.0.1:8765"), ("--forwarded-allow-ips", ""),
                                     ("--forwarder-headers", ""), ("--certfile", f"/proc/self/fd/{cert}"),
                                     ("--keyfile", f"/proc/self/fd/{key}")):
                self.assertEqual(command[command.index(option) + 1], expected)
            return subprocess.CompletedProcess(command, 0)
        with patch.object(launcher.subprocess, "run", side_effect=fake_launch) as run, \
             contextlib.redirect_stdout(output):
            code = launcher.main(["--config", str(self.config), "--localhost-tls", *args])
        self.assertNotIn(str(self.folder), output.getvalue())
        self.assertNotIn("PRIVATE KEY", output.getvalue())
        return code, run

    def test_direct_tls_check_and_run_use_pinned_files(self):
        code, run = self.invoke("--check")
        self.assertEqual(code, 0)
        run.assert_not_called()
        code, run = self.invoke("--run")
        self.assertEqual(code, 0)
        run.assert_called_once()
        for fd in run.call_args.kwargs["pass_fds"]:
            with self.assertRaises(OSError):
                os.fstat(fd)

    def test_explicit_calendar_consent_requires_tls_and_separate_profile(self):
        expected = "nexus_adaptacao.local_calendar_consent:application_factory()"
        self.assertEqual(launcher.build_command((5, 6), calendar_consent=True)[-1], expected)
        with self.assertRaises(ValueError):
            launcher.build_command(calendar_consent=True)
        with self.assertRaises(ValueError):
            launcher.build_command((5, 6), first_enrollment=True, calendar_consent=True)

    def test_explicit_first_enrollment_selects_only_the_ceremony(self):
        import base64
        self.config.write_text(json.dumps({
            "NEXUS_GOOGLE_ENROLLMENT_ENABLED": "1", "NEXUS_GOOGLE_ORIGIN": "https://localhost",
            "NEXUS_GOOGLE_CLIENT_ID": "fixture-id", "NEXUS_GOOGLE_CLIENT_SECRET": "fixture-secret",
            "NEXUS_GOOGLE_ENCRYPTION_KEY_B64": base64.b64encode(b"e" * 32).decode(),
            "NEXUS_GOOGLE_INDEX_KEY_B64": base64.b64encode(b"i" * 32).decode(),
            "NEXUS_GOOGLE_ENROLLMENT_POSTGRES_DSN": (
                "postgresql://nexus_pilot_runtime_v1:fixture@127.0.0.1/disposable"
                "?sslmode=require&require_auth=scram-sha-256"),
        }))
        code, process = self.invoke("--first-enrollment", "--run")
        self.assertEqual(code, 0)
        self.assertEqual(process.call_args.args[0][-1],
                         "nexus_adaptacao.google_integration_runtime:local_first_enrollment()")
        with self.assertRaises(ValueError):
            launcher.build_command(first_enrollment=True)
        code, process = self.invoke("--run")
        self.assertEqual(code, 2)
        process.assert_not_called()

    def test_invalid_san_time_or_key_pair_fails_closed(self):
        for params in ({"dns": "localhost.evil.test"}, {"expired": True}):
            self.issue(**params)
            code, run = self.invoke("--run")
            self.assertEqual(code, 2)
            run.assert_not_called()
        self.issue()
        self.keyfile.write_text("wrong-private-key")
        code, run = self.invoke("--run")
        self.assertEqual(code, 2)
        run.assert_not_called()

    def test_mismatched_or_encrypted_key_prevents_run(self):
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import ec
        foreign = ec.generate_private_key(ec.SECP256R1())
        for key, protection in ((foreign, serialization.NoEncryption()),
                                (self.key, serialization.BestAvailableEncryption(b"fictional-passphrase"))):
            self.keyfile.write_bytes(key.private_bytes(serialization.Encoding.PEM,
                serialization.PrivateFormat.PKCS8, protection))
            code, run = self.invoke("--run")
            self.assertEqual(code, 2)
            run.assert_not_called()

    def test_exposed_missing_or_symlinked_key_fails_closed(self):
        self.keyfile.chmod(0o644)
        code, run = self.invoke("--run")
        self.assertEqual(code, 2)
        run.assert_not_called()
        saved = self.keyfile.with_suffix(".saved")
        self.keyfile.rename(saved)
        saved.chmod(0o600)
        code, run = self.invoke("--run")
        self.assertEqual(code, 2)
        run.assert_not_called()
        self.keyfile.symlink_to(saved)
        code, run = self.invoke("--run")
        self.assertEqual(code, 2)
        run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
