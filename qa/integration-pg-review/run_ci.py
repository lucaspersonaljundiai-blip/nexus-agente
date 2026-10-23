"""Disposable real-PostgreSQL checks; accepts a suite name, never a DSN."""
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
from urllib.parse import urlencode, quote

QA = Path(__file__).resolve().parents[1]


def verify_sources(folder):
    manifest = json.loads((folder / "manifest.json").read_text())
    package = (folder / "package").resolve()
    for path, sha in manifest["files"].items():
        target = (package / path).resolve()
        if not target.is_relative_to(package) or hashlib.sha256(target.read_bytes()).hexdigest() != sha:
            raise RuntimeError("Snapshot hash mismatch: " + path)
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


def main(mode):
    if mode not in ("receipts", "webhook"):
        raise RuntimeError("Select receipts or webhook")
    if os.geteuid() == 0 or os.environ.get("NEXUS_INTEGRATION_PG_REVIEW") != "local-synthetic-only":
        raise RuntimeError("Non-root, explicit isolated lab opt-in required")
    if any(k.startswith("PG") for k in os.environ):
        raise RuntimeError("Ambient PG settings forbidden")
    folder = QA / ("receipt-pg-review" if mode == "receipts" else "deployed-pg-review")
    manifest = verify_sources(folder)
    sys.path[:0] = [str(folder), str(folder / "package")]
    import psycopg
    from psycopg import sql
    pg_bin = Path("/usr/lib/postgresql/16/bin")
    version = subprocess.check_output([str(pg_bin / "postgres"), "--version"], text=True).strip()
    if " 16." not in version:
        raise RuntimeError("PostgreSQL 16 required")
    parent = Path(tempfile.mkdtemp(prefix="nexus-int-", dir="/tmp"))
    root = parent / ("morpheus-receipt-pg-lab" if mode == "receipts" else "webhook-pg-lab")
    root.mkdir(mode=0o700)
    data = root / "data"
    owner = "nexus_receipt_owner" if mode == "receipts" else getpass.getuser()
    dbname = "nexus_receipt_lab" if mode == "receipts" else "nexus_webhook_lab"
    port = 55441 if mode == "receipts" else 55442
    socket_dir = root / "socket"
    socket_dir.mkdir(mode=0o700)
    host = "127.0.0.1" if mode == "receipts" else str(socket_dir)
    evidence = QA / "integration-pg-review/evidence"
    evidence.mkdir(exist_ok=True)
    report = {"suite": mode, "started_at": datetime.now(timezone.utc).isoformat(),
              "git_sha": os.environ.get("GITHUB_SHA"), "run_id": os.environ.get("GITHUB_RUN_ID"),
              "upstream_sha": manifest["upstream_sha"], "postgres": version,
              "python": sys.version, "psycopg": importlib.metadata.version("psycopg"),
              "source_files_verified": len(manifest["files"]),
              "status": "incomplete", "real_provider_calls": 0}
    ctl = [str(pg_bin / "pg_ctl"), "-D", str(data)]
    started = False
    rc = 1
    try:
        subprocess.run([str(pg_bin / "initdb"), "-D", str(data), "-U", owner,
                        "--auth-local=" + ("reject" if mode == "receipts" else "trust"),
                        "--auth-host=" + ("trust" if mode == "receipts" else "reject"),
                        "--encoding=UTF8", "--no-locale"], check=True, capture_output=True)
        marker = "morpheus-receipt-local-synthetic-v1" if mode == "receipts" else "nexus-webhook-local-synthetic-v1"
        (root / "LOCAL_SYNTHETIC_ONLY").write_text(marker + "\n")
        with (data / "postgresql.conf").open("a") as f:
            f.write("\nlisten_addresses = '" + ("127.0.0.1" if mode == "receipts" else "") + "'\n")
            f.write("port = " + str(port) + "\nunix_socket_directories = '" + ("" if mode == "receipts" else str(socket_dir)) + "'\n")
            f.write("unix_socket_permissions = 0700\nfsync = on\nsynchronous_commit = on\nfull_page_writes = on\ndefault_transaction_isolation = 'read committed'\n")
        subprocess.run(ctl + ["-l", str(root / "server.log"), "start", "-w"], check=True, capture_output=True)
        started = True
        with psycopg.connect(host=host, port=port, user=owner, dbname="postgres", autocommit=True, connect_timeout=5) as db:
            assert Path(db.execute("SHOW data_directory").fetchone()[0]).resolve() == data
            assert db.execute("SHOW listen_addresses").fetchone()[0] == ("127.0.0.1" if mode == "receipts" else "")
            for setting in ("fsync", "synchronous_commit", "full_page_writes"):
                assert db.execute(sql.SQL("SHOW {}").format(sql.Identifier(setting))).fetchone()[0] == "on"
            db.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(dbname)))
            if mode == "webhook":
                db.execute("CREATE ROLE nexus_webhook_denied LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS")
        if mode == "receipts":
            from scripts import morpheus_receipt_pg_review as review
            review.validate_local_opt_in(root, opt_in=review.MARKER, uid=os.geteuid(), env=os.environ)
            suite = review.real_suite(review.LocalDatabase(root, psycopg.connect))
            expected = 9
            report["transport"] = "127.0.0.1:55441; disposable cluster"
            report["least_privilege_tested"] = False
        else:
            from test_integration import build_suite
            dsn = "postgresql://" + quote(owner) + "@/" + dbname + "?" + urlencode({"host":host,"port":port})
            denied_dsn = "postgresql://nexus_webhook_denied@/" + dbname + "?" + urlencode({"host":host,"port":port})
            suite = build_suite(dsn, denied_dsn, ctl, root)
            expected = 10
            report["transport"] = "private Unix socket; TCP disabled"
            report["http_transport"] = "in-process WSGI; live HTTPS checked separately"
        assert suite.countTestCases() == expected
        with (evidence / (mode + "-tests.log")).open("w") as log:
            result = unittest.TextTestRunner(stream=log, verbosity=2, resultclass=EvidenceResult).run(suite)
        print((evidence / (mode + "-tests.log")).read_text())
        report.update(tests_run=result.testsRun, failures=len(result.failures), errors=len(result.errors),
                      skipped=len(result.skipped), cases=result.cases)
        passed = (result.wasSuccessful() and result.testsRun == expected and not result.skipped
                  and not result.expectedFailures and not result.unexpectedSuccesses)
        verify_sources(folder)
        report["sources_unchanged_after_tests"] = True
        report["status"] = "passed" if passed else "failed"
        rc = 0 if passed else 1
    finally:
        if started:
            subprocess.run(ctl + ["stop", "-m", "fast", "-w"], capture_output=True)
            report["shutdown_confirmed"] = subprocess.run(ctl + ["status"], capture_output=True).returncode == 3
            if not report["shutdown_confirmed"]:
                report["status"] = "shutdown_failed"
                rc = 1
        report["finished_at"] = datetime.now(timezone.utc).isoformat()
        (evidence / (mode + "-result.json")).write_text(json.dumps(report, indent=2) + "\n")
        if not started or report.get("shutdown_confirmed"):
            shutil.rmtree(parent)
    print(json.dumps(report, indent=2))
    return rc


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1]))
