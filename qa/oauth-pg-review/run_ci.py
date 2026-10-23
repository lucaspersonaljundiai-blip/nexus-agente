"""Run the unchanged OAuth review fixtures against a disposable PostgreSQL 16.

No DSN or remote database is accepted. The cluster is owned by the current
non-root user and listens only on a private Unix socket. No provider is called.
"""
from datetime import datetime, timezone
import getpass
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
PACKAGE = HERE / "package"
sys.path[:0] = [str(PACKAGE / "nexus_integrado"), str(PACKAGE / "nexus_integrado/tests")]


def verify_sources():
    manifest = json.loads((HERE / "manifest.json").read_text())
    for name, expected in manifest["files"].items():
        path = (PACKAGE / name).resolve()
        if not path.is_relative_to(PACKAGE) or hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            raise RuntimeError("Review source hash mismatch: " + name)
    return manifest


class EvidenceResult(unittest.TextTestResult):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.cases = []

    def addSuccess(self, test):
        super().addSuccess(test)
        self.cases.append({"test": test.id(), "status": "passed"})

    def addFailure(self, test, err):
        super().addFailure(test, err)
        self.cases.append({"test": test.id(), "status": "failed"})

    def addError(self, test, err):
        super().addError(test, err)
        self.cases.append({"test": test.id(), "status": "error"})

    def addSkip(self, test, reason):
        super().addSkip(test, reason)
        self.cases.append({"test": test.id(), "status": "skipped"})


def main():
    if os.geteuid() == 0:
        raise RuntimeError("Use the disposable runner's non-root user")
    manifest = verify_sources()
    if "--verify-only" in sys.argv:
        print("All review source hashes verified")
        return 0
    if os.environ.get("NEXUS_PG_REAL_TESTS") != "local-synthetic-only":
        raise RuntimeError("Explicit synthetic lab opt-in required")
    import psycopg
    from psycopg import sql

    pg_bin = Path("/usr/lib/postgresql/16/bin")
    version = subprocess.check_output([str(pg_bin / "postgres"), "--version"], text=True).strip()
    if " 16." not in version:
        raise RuntimeError("PostgreSQL 16 required")
    evidence_dir = HERE / "evidence"
    evidence_dir.mkdir(exist_ok=True)
    report = {
        "started_at": datetime.now(timezone.utc).isoformat(),
        "git_sha": os.environ.get("GITHUB_SHA"),
        "run_id": os.environ.get("GITHUB_RUN_ID"),
        "postgres": version,
        "python": sys.version,
        "psycopg": importlib.metadata.version("psycopg"),
        "cryptography": importlib.metadata.version("cryptography"),
        "archive_sha256": manifest["archive_sha256"],
        "upstream_sha": manifest["upstream_sha"],
        "source_files_verified": len(manifest["files"]),
        "transport": "private Unix socket; TCP disabled",
        "providers": "Google/identity simulated; no WhatsApp or Calendar calls",
        "status": "incomplete",
    }
    # A short private path also stays below the Unix socket pathname limit.
    parent = Path(tempfile.mkdtemp(prefix="nexus-pg-", dir="/tmp"))
    root = parent / "pg-local-lab"
    root.mkdir(mode=0o700)
    data = root / "data"
    socket_dir = root / "socket"
    socket_dir.mkdir(mode=0o700)
    (root / "LOCAL_SYNTHETIC_ONLY").write_text("nexus-oauth-local-lab-v1\n")
    (root / "install").mkdir()
    (root / "install/bin").symlink_to(pg_bin, target_is_directory=True)
    os.environ["NEXUS_PG_TEST_ROOT"] = str(root)
    ctl = [str(pg_bin / "pg_ctl"), "-D", str(data)]
    started = False
    exit_code = 1
    try:
        subprocess.run([str(pg_bin / "initdb"), "-D", str(data), "--auth-local=trust",
                        "--auth-host=reject", "--no-locale", "--encoding=UTF8"],
                       check=True, capture_output=True)
        with (data / "postgresql.conf").open("a") as f:
            f.write("\nlisten_addresses = ''\nport = 55439\n")
            f.write("unix_socket_directories = '" + str(socket_dir) + "'\n")
            f.write("unix_socket_permissions = 0700\nfsync = on\nsynchronous_commit = on\nfull_page_writes = on\n")
        subprocess.run(ctl + ["-l", str(root / "server.log"), "start", "-w"], check=True, capture_output=True)
        started = True
        with psycopg.connect(host=str(socket_dir), port=55439, user=getpass.getuser(),
                              dbname="postgres", connect_timeout=5, autocommit=True) as db:
            assert Path(db.execute("SHOW data_directory").fetchone()[0]).resolve() == data
            assert db.execute("SHOW listen_addresses").fetchone()[0] == ""
            assert Path(db.execute("SHOW unix_socket_directories").fetchone()[0]).resolve() == socket_dir
            for setting in ("fsync", "synchronous_commit", "full_page_writes"):
                assert db.execute(sql.SQL("SHOW {} ").format(sql.Identifier(setting))).fetchone()[0] == "on"
            db.execute("CREATE ROLE nexus_oauth_test_app LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS")
            db.execute("CREATE DATABASE nexus_oauth_lab")
        # Import only after the opt-in and dedicated cluster identity checks.
        import test_google_oauth_pg_real as real
        suite = unittest.defaultTestLoader.loadTestsFromTestCase(real.RealPostgresTests)
        assert suite.countTestCases() == 11, "Unexpected test count"
        with (evidence_dir / "postgres-tests.log").open("w") as log:
            result = unittest.TextTestRunner(stream=log, verbosity=2, resultclass=EvidenceResult).run(suite)
        print((evidence_dir / "postgres-tests.log").read_text())
        report.update(tests_run=result.testsRun, failures=len(result.failures), errors=len(result.errors),
                      skipped=len(result.skipped), expected_failures=len(result.expectedFailures),
                      unexpected_successes=len(result.unexpectedSuccesses), cases=result.cases)
        passed = (result.wasSuccessful() and result.testsRun == 11 and not result.skipped
                  and not result.expectedFailures and not result.unexpectedSuccesses)
        verify_sources()
        report["sources_unchanged_after_tests"] = True
        report["status"] = "passed" if passed else "failed"
        exit_code = 0 if passed else 1
    finally:
        if started:
            subprocess.run(ctl + ["stop", "-m", "fast", "-w"], capture_output=True)
            stopped = subprocess.run(ctl + ["status"], capture_output=True).returncode == 3
            report["shutdown_confirmed"] = stopped
            if not stopped:
                report["status"] = "shutdown_failed"
                exit_code = 1
        report["finished_at"] = datetime.now(timezone.utc).isoformat()
        (evidence_dir / "result.json").write_text(json.dumps(report, indent=2) + "\n")
        if not started or report.get("shutdown_confirmed"):
            shutil.rmtree(parent)
    print(json.dumps(report, indent=2))
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
