"""Execute only the reviewed native V8 PostgreSQL gate in v7_disposable.

Default/--inspect verifies the package and imports the selected tests without
opening a database connection. --run requires existing owner and runtime DSNs.
It never creates a role or database or touches the live checkout.
"""
from __future__ import annotations

import argparse
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timezone
import hashlib
import importlib
import io
import json
import logging
import os
from pathlib import Path
import sys
import time
import traceback
import types
import unittest
from urllib.parse import quote, quote_plus

ROOT = Path(__file__).resolve().parent
DATABASE = "v7_disposable"
TARGETS = (
    "tests.test_v8_booking_origin_pg.BookingOriginPgTests",
    "tests.test_v8_session_briefing_pg.NativeBriefingPgTests",
    "tests.test_v8_booking_change_pg.BookingChangePgTests",
)
EXPECTED = (6, 8, 6)
sys.dont_write_bytecode = True


class GateRefused(RuntimeError):
    pass


def verify_package():
    manifest = json.loads((ROOT / "gate_manifest.json").read_text())
    if (manifest.get("test_classes") != list(TARGETS) or manifest.get("expected_tests") != sum(EXPECTED)
            or manifest.get("source_commit_expected") != "ce6752ae71cdfd92d2b30d5105ed0f60a3826637"):
        raise GateRefused("UNREVIEWED_PACKAGE_TARGET")
    for item in manifest["files"]:
        relative = Path(item["path"])
        if relative.is_absolute() or ".." in relative.parts:
            raise GateRefused("UNSAFE_PACKAGE_PATH")
        path = ROOT / relative
        if path.is_symlink() or not path.is_file() or not path.resolve().is_relative_to(ROOT.resolve()):
            raise GateRefused("PACKAGE_FILE_UNAVAILABLE")
        content = path.read_bytes()
        if (len(content) != item["size"] or
                hashlib.sha256(content).hexdigest() != item["sha256"]):
            raise GateRefused("PACKAGE_CONTENT_MISMATCH")
        if path.suffix == ".sql":
            import re
            if re.search(r"\b(?:CREATE|ALTER|DROP)\s+(?:ROLE|USER|DATABASE)\b", content.decode(), re.I):
                raise GateRefused("ROLE_OR_DATABASE_PROVISIONING_FORBIDDEN")
        if path.suffix == ".py":
            compile(content, str(path), "exec")
    return manifest


def hydrate(base):
    """Read the exact deployed checkout, but copy into this separate gate only."""
    import shutil
    import subprocess
    base = base.resolve()
    if ROOT.resolve().is_relative_to(base) or base.is_relative_to(ROOT.resolve()):
        raise GateRefused("LIVE_CHECKOUT_MUST_REMAIN_SEPARATE")
    manifest = json.loads((ROOT / "gate_manifest.json").read_text())
    commit = subprocess.run(["git", "-C", str(base), "rev-parse", "HEAD"],
        check=True, capture_output=True, text=True).stdout.strip()
    if commit != manifest["source_commit_expected"]:
        raise GateRefused("LIVE_BASELINE_COMMIT_MISMATCH")
    for item in manifest["files"]:
        if item.get("source") != "baseline":
            continue
        relative = Path(item["path"])
        if relative.is_absolute() or ".." in relative.parts:
            raise GateRefused("UNSAFE_PACKAGE_PATH")
        source, target = base / relative, ROOT / relative
        if (not source.is_file() or source.is_symlink()
                or not source.resolve().is_relative_to(base)
                or target.is_symlink() or not target.resolve().is_relative_to(ROOT.resolve())):
            raise GateRefused("BASELINE_SOURCE_UNAVAILABLE")
        content = source.read_bytes()
        if len(content) != item["size"] or hashlib.sha256(content).hexdigest() != item["sha256"]:
            raise GateRefused("BASELINE_SOURCE_HASH_MISMATCH")
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists() and target.read_bytes() != content:
            raise GateRefused("EXISTING_GATE_CONTENT_MISMATCH")
        target.write_bytes(content)
    print(json.dumps({"status": "BASELINE_COPIED_TO_ISOLATED_GATE", "baseline_commit": commit,
                      "database_connections": 0, "live_checkout_modified": False}))


def source_namespaces():
    # Namespace packages in this repository must not resolve to a third-party
    # package or to modules in the deployed worker's checkout.
    sys.path.insert(0, str(ROOT))
    for name in ("scripts", "tests", "nexus_integrado"):
        if not (ROOT / name / "__init__.py").exists():
            module = types.ModuleType(name)
            module.__package__ = name
            module.__path__ = [str(ROOT / name)]
            sys.modules[name] = module


def groups():
    source_namespaces()
    result = []
    for name, expected in zip(TARGETS, EXPECTED):
        module_name, class_name = name.rsplit(".", 1)
        cls = getattr(importlib.import_module(module_name), class_name)
        suite = unittest.defaultTestLoader.loadTestsFromTestCase(cls)
        if suite.countTestCases() != expected:
            raise GateRefused("UNEXPECTED_TEST_COUNT")
        result.append(suite)
    return result


def disable_provider_io(event, args):
    # psycopg uses libpq for its PostgreSQL connections. These tests require
    # no HTTP, Python socket connection, process launch, upload, or message.
    if event in {"urllib.Request", "socket.connect", "subprocess.Popen", "os.system"}:
        raise GateRefused("UNEXPECTED_NON_DATABASE_IO")


class SafeResult(unittest.TestResult):
    def __init__(self, redactions):
        super().__init__()
        self.outcomes = []
        self.redactions = redactions
        self.started = {}

    def startTest(self, test):
        super().startTest(test)
        self.started[test.id()] = time.monotonic()

    def detail(self, error):
        kind, exception, tb = error
        frames = []
        for frame in traceback.extract_tb(tb):
            path = Path(frame.filename)
            label = str(path.relative_to(ROOT)) if path.is_relative_to(ROOT) else path.name
            frames.append({"file": label, "line": frame.lineno, "function": frame.name})
        data = {"exception": kind.__name__, "frames": frames}
        sqlstate = getattr(exception, "sqlstate", None)
        if isinstance(sqlstate, str) and len(sqlstate) == 5 and sqlstate.isalnum():
            data["sqlstate"] = sqlstate
        # Database/network exception bodies are deliberately not printed.
        if issubclass(kind, AssertionError):
            message = str(exception)
            for value in self.redactions:
                message = message.replace(value, "[REDACTED]")
            data["assertion"] = message[:1500]
        return data

    def record(self, test, status, detail=None):
        item = {"test": test.id(), "status": status}
        if test.id() in self.started:
            item["seconds"] = round(time.monotonic() - self.started[test.id()], 3)
        if detail is not None:
            item["detail"] = detail
        self.outcomes.append(item)

    def addSuccess(self, test):
        super().addSuccess(test)
        self.record(test, "PASSED")

    def addFailure(self, test, error):
        super().addFailure(test, error)
        self.record(test, "FAILED", self.detail(error))

    def addError(self, test, error):
        super().addError(test, error)
        self.record(test, "ERROR", self.detail(error))

    def addSkip(self, test, reason):
        super().addSkip(test, reason)
        self.record(test, "SKIPPED")

    def addSubTest(self, test, subtest, error):
        super().addSubTest(test, subtest, error)
        if error is not None:
            self.record(test, "SUBTEST_FAILURE", self.detail(error))


def run(manifest):
    import psycopg
    from psycopg.conninfo import conninfo_to_dict, make_conninfo
    sys.addaudithook(disable_provider_io)

    secrets = set()
    derived = []
    for name in ("NEXUS_CATALOG_DATABASE_URL", "NEXUS_V6_PRIVATE_DATABASE_URL"):
        original = os.environ.get(name)
        if not original:
            raise GateRefused("EXISTING_DATABASE_CREDENTIAL_REQUIRED")
        fields = conninfo_to_dict(original)
        secrets.add(original)
        secrets.update(value for value in fields.values() if isinstance(value, str) and len(value) > 3)
        fields["dbname"] = DATABASE
        dsn = make_conninfo(**fields)
        if conninfo_to_dict(dsn).get("dbname") != DATABASE:
            raise GateRefused("DISPOSABLE_DATABASE_NAME_REQUIRED")
        derived.append(dsn)
        secrets.add(dsn)
    owner_dsn, runtime_dsn = derived
    for value in tuple(secrets):
        secrets.update((quote(value, safe=""), quote_plus(value)))
    original_connect = psycopg.connect

    def guarded_connect(conninfo="", **kwargs):
        if (conninfo not in derived or any(key in kwargs for key in
                ("dbname", "database", "host", "hostaddr", "port", "user", "password", "service"))):
            raise GateRefused("UNAPPROVED_DATABASE_CONNECTION")
        kwargs.setdefault("connect_timeout", 10)
        conn = original_connect(conninfo, **kwargs)
        try:
            if conn.execute("SELECT current_database()").fetchone() != (DATABASE,):
                raise GateRefused("REFUSING_NON_DISPOSABLE_DATABASE")
        except BaseException:
            conn.close()
            raise
        return conn

    # This remains an ordinary connection to the already existing disposable
    # database, held to serialize another copy of this exact gate.
    lock = guarded_connect(owner_dsn, autocommit=True)
    try:
        if not lock.execute("SELECT pg_try_advisory_lock(780820261120)").fetchone()[0]:
            raise GateRefused("DISPOSABLE_GATE_ALREADY_RUNNING")
        if not lock.execute("SELECT 1 FROM pg_roles WHERE rolname='nexus_v6_runtime'").fetchone():
            raise GateRefused("EXISTING_RUNTIME_ROLE_REQUIRED_NO_ROLE_CREATION")
        with guarded_connect(runtime_dsn, autocommit=True) as runtime:
            if runtime.execute("SELECT current_user").fetchone() != ("nexus_v6_runtime",):
                raise GateRefused("EXISTING_RUNTIME_IDENTITY_REQUIRED")
            runtime.execute("SET ROLE nexus_v6_runtime")
        others = lock.execute("SELECT count(*) FROM pg_stat_activity WHERE datname=current_database() "
            "AND pid<>pg_backend_pid() AND backend_type='client backend'").fetchone()[0]
        if others:
            raise GateRefused("DISPOSABLE_DATABASE_IN_USE")
        os.environ["NEXUS_V7_DISPOSABLE_TEST_DSN"] = owner_dsn
        os.environ["NEXUS_V7_DISPOSABLE_RUNTIME_DSN"] = runtime_dsn
        psycopg.connect = guarded_connect
        result = SafeResult(sorted(secrets, key=len, reverse=True))
        suites = groups()
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            # Keep all three classes serially in one suite. unittest tears down each class
            # before the next one, and each fixture has its own DB identity gate.
            unittest.TestSuite(suites).run(result)
        passed = result.testsRun == sum(EXPECTED) and result.wasSuccessful() and not result.skipped
        report = {
            "status": "PASSED" if passed else "FAILED_OR_INCOMPLETE",
            "timestamp_utc": datetime.now(timezone.utc).isoformat(),
            "database": DATABASE,
            "source_commit_expected": manifest["source_commit_expected"],
            "manifest_sha256": hashlib.sha256((ROOT / "gate_manifest.json").read_bytes()).hexdigest(),
            "expected_tests": sum(EXPECTED),
            "tests_run": result.testsRun,
            "failures": len(result.failures),
            "errors": len(result.errors),
            "skipped": len(result.skipped),
            "outcomes": result.outcomes,
            "provider_calls": 0,
            "production_database_used": False,
            "role_creation_performed": False,
            "native_v8_origin": True,
            "fake_v7_ancestry_created": False,
            "live_checkout_modified": False,
        }
        (ROOT / "gate_result.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
        print(json.dumps(report, ensure_ascii=False))
        return 0 if passed else 1
    finally:
        psycopg.connect = original_connect
        lock.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--run", action="store_true")
    parser.add_argument("--inspect", action="store_true")
    parser.add_argument("--hydrate-from", type=Path, help="Copy only hash-pinned unchanged baseline files into this isolated gate")
    args = parser.parse_args()
    if args.run and args.hydrate_from:
        raise GateRefused("HYDRATE_AND_INSPECT_BEFORE_RUNNING")
    if args.hydrate_from:
        hydrate(args.hydrate_from)
    manifest = verify_package()
    logging.disable(logging.CRITICAL)
    if not args.run:
        sys.addaudithook(disable_provider_io)
        os.environ.pop("NEXUS_V7_DISPOSABLE_TEST_DSN", None)
        os.environ.pop("NEXUS_V7_DISPOSABLE_RUNTIME_DSN", None)
        suites = groups()
        print(json.dumps({"status": "PACKAGE_VERIFIED_NO_DATABASE_CONNECTION",
            "root": str(ROOT), "files": len(manifest["files"]),
            "tests": [test.id() for suite in suites for test in suite],
            "expected_tests": sum(EXPECTED)}, ensure_ascii=False))
        return 0
    return run(manifest)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except GateRefused as exc:
        print(json.dumps({"status": "REFUSED", "reason": str(exc)}))
        sys.exit(2)
    except Exception as exc:
        print(json.dumps({"status": "BLOCKED", "exception": type(exc).__name__}))
        sys.exit(3)
