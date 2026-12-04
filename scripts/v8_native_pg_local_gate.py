"""Run the frozen 20-case gate in a newly created local PostgreSQL cluster.

This developer-only runner never discovers credentials or contacts Render.
It requires explicit paths, refuses an existing lab, and disables TCP. The
application owner and runtime are distinct, non-superuser local roles. The
frozen gate remains unchanged; its report is nested in a local-only envelope.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shlex
import shutil
import stat
import subprocess
import sys


MANIFEST_SHA = "135bdca5a72cb927fd364d61db4e150d82ebd1f471a75a3daff090b12c2df025"
DATABASE = "v7_disposable"
OWNER = "nexus_inbox_teste"
RUNTIME = "nexus_v6_runtime"
ADMIN = "nexus_pg_local_admin"
PORT = 55432


def stamp():
    return datetime.now(timezone.utc).isoformat()


def safe_environment():
    return {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "TZ": "UTC",
        "PYTHONDONTWRITEBYTECODE": "1",
    }


def cleanup_cluster(pg_bin, data, run, started):
    """Always return evidence, including when start/stop acknowledgements time out."""
    result = {"local_server_stopped": False, "cleanup_errors": []}
    if not data.is_dir():
        result["cleanup_status"] = "CLUSTER_NOT_CREATED"
        return result
    if started or (data / "postmaster.pid").exists():
        try:
            stopped = run([str(pg_bin / "pg_ctl"), "-D", str(data), "-m", "fast",
                           "-w", "-t", "20", "stop"], "stop", check=False)
            result["stop_exit_code"] = stopped.returncode
        except Exception as exc:
            result["cleanup_errors"].append({"step": "stop", "type": type(exc).__name__})
    try:
        status = run([str(pg_bin / "pg_ctl"), "-D", str(data), "status"], "status", check=False)
        result["status_exit_code"] = status.returncode
        result["local_server_stopped"] = status.returncode == 3
    except Exception as exc:
        result["cleanup_errors"].append({"step": "status", "type": type(exc).__name__})
    result["cleanup_status"] = "VERIFIED_NOT_RUNNING" if result["local_server_stopped"] else "UNCONFIRMED"
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lab", type=Path, required=True)
    parser.add_argument("--package", type=Path, required=True)
    parser.add_argument("--pg-bin", type=Path, required=True)
    parser.add_argument("--manifest", type=Path)
    parser.add_argument("--gate-runner", type=Path)
    parser.add_argument("--execution-environment", default="LOCAL_CODING_SANDBOX_ONLY",
        choices=("LOCAL_CODING_SANDBOX_ONLY", "GITHUB_ACTIONS_DISPOSABLE"))
    args = parser.parse_args()
    if args.execution_environment == "GITHUB_ACTIONS_DISPOSABLE" and os.environ.get("GITHUB_ACTIONS") != "true":
        raise RuntimeError("GITHUB_ACTIONS_CONTEXT_REQUIRED")
    if os.geteuid() == 0:
        raise RuntimeError("LOCAL_NON_ROOT_USER_REQUIRED")
    lab, package, pg_bin = (path.resolve() for path in (args.lab, args.package, args.pg_bin))
    if lab.exists() or package.is_relative_to(lab) or lab.is_relative_to(package):
        raise RuntimeError("NEW_SEPARATE_LAB_DIRECTORY_REQUIRED")
    manifest_path = (args.manifest or package / "gate_manifest.json").resolve()
    frozen_runner = (args.gate_runner or package / "run_gate.py").resolve()
    manifest_raw = manifest_path.read_bytes()
    if hashlib.sha256(manifest_raw).hexdigest() != MANIFEST_SHA:
        raise RuntimeError("FROZEN_MANIFEST_MISMATCH")
    manifest = json.loads(manifest_raw)
    if manifest["expected_tests"] != 20 or manifest["database"] != DATABASE:
        raise RuntimeError("UNREVIEWED_GATE")
    for item in manifest["files"]:
        relative = Path(item["path"])
        source = frozen_runner if item["path"] == "run_gate.py" else package / relative
        if (relative.is_absolute() or ".." in relative.parts or source.is_symlink()
                or (source != frozen_runner and not source.resolve().is_relative_to(package))):
            raise RuntimeError("UNSAFE_SOURCE_PATH")
        raw = source.read_bytes()
        if len(raw) != item["size"] or hashlib.sha256(raw).hexdigest() != item["sha256"]:
            raise RuntimeError("FROZEN_SOURCE_MISMATCH")
    for name in ("postgres", "initdb", "pg_ctl"):
        if not (pg_bin / name).is_file():
            raise RuntimeError("POSTGRES_BINARY_REQUIRED")
    socket = lab / "socket"
    if len(os.fsencode(str(socket / (".s.PGSQL." + str(PORT))))) >= 104:
        raise RuntimeError("UNIX_SOCKET_PATH_TOO_LONG")
    lab.mkdir(mode=0o700)
    socket.mkdir(mode=0o700)
    copied = lab / "package"
    copied.mkdir(mode=0o700)
    (copied / "gate_manifest.json").write_bytes(manifest_raw)
    for item in manifest["files"]:
        target = copied / item["path"]
        target.parent.mkdir(parents=True, exist_ok=True)
        source = frozen_runner if item["path"] == "run_gate.py" else package / item["path"]
        shutil.copyfile(source, target)
    data = lab / "data"
    env = safe_environment()
    report = {
        "schema_version": 1,
        "environment": args.execution_environment,
        "started_at_utc": stamp(),
        "status": "PREPARING",
        "manifest_sha256": MANIFEST_SHA,
        "source_files_verified": len(manifest["files"]),
        "local_runner_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "tests_expected": 20,
        "database": DATABASE,
        "remote_render_gate_executed": False,
        "operational_database_used": False,
        "provider_calls": 0,
        "local_roles_created_before_gate": [],
        "local_server_stopped": False,
    }
    if args.execution_environment == "GITHUB_ACTIONS_DISPOSABLE":
        report["github_actions"] = {
            name: os.environ.get(name) for name in ("GITHUB_RUN_ID", "GITHUB_RUN_ATTEMPT", "GITHUB_SHA", "GITHUB_JOB")
        }

    def run(command, label, timeout=30, *, process_env=None, check=True):
        completed = subprocess.run(command, cwd=lab, env=process_env or env,
            text=True, capture_output=True, timeout=timeout)
        (lab / (label + ".stdout.txt")).write_text(completed.stdout)
        (lab / (label + ".stderr.txt")).write_text(completed.stderr)
        if check and completed.returncode:
            raise RuntimeError(label.upper() + "_FAILED")
        return completed

    started = False
    try:
        run([sys.executable, "-I", str(copied / "run_gate.py"), "--inspect"], "inspect")
        version = run([str(pg_bin / "postgres"), "--version"], "version").stdout.strip()
        report["postgres_version"] = version
        run([str(pg_bin / "initdb"), "-D", str(data), "-U", ADMIN,
             "--auth-local=trust", "--auth-host=reject", "--encoding=UTF8",
             "--locale=C.UTF-8", "--no-instructions"], "initdb")
        settings = ["-c", "listen_addresses=", "-c", "unix_socket_directories=" + str(socket),
            "-c", "unix_socket_permissions=0700", "-c", "port=" + str(PORT),
            "-c", "max_connections=20", "-c", "shared_buffers=16MB", "-c", "timezone=UTC"]
        start = run([str(pg_bin / "pg_ctl"), "-D", str(data), "-l", str(lab / "postgres.log"),
                    "-o", shlex.join(settings), "-w", "-t", "20", "start"], "start", check=False)
        started = (data / "postmaster.pid").exists()
        if start.returncode or not started:
            raise RuntimeError("LOCAL_POSTGRES_START_FAILED")

        import psycopg
        from psycopg.conninfo import make_conninfo
        def dsn(user, database=DATABASE):
            return make_conninfo(host=str(socket), port=PORT, user=user,
                                 dbname=database, connect_timeout=5)

        with psycopg.connect(dsn(ADMIN, "postgres"), autocommit=True) as conn:
            actual_data = Path(conn.execute("SHOW data_directory").fetchone()[0]).resolve()
            actual_socket = conn.execute("SHOW unix_socket_directories").fetchone()[0]
            actual_listen = conn.execute("SHOW listen_addresses").fetchone()[0]
            if actual_data != data or actual_socket != str(socket) or actual_listen != "":
                raise RuntimeError("LOCAL_CLUSTER_IDENTITY_MISMATCH")
            if conn.execute("SELECT inet_server_addr()").fetchone() != (None,):
                raise RuntimeError("LOCAL_UNIX_SOCKET_REQUIRED")
            conn.execute("CREATE ROLE nexus_inbox_teste LOGIN NOSUPERUSER NOCREATEDB "
                         "NOCREATEROLE NOREPLICATION NOBYPASSRLS")
            conn.execute("CREATE ROLE nexus_v6_runtime LOGIN NOSUPERUSER NOCREATEDB "
                         "NOCREATEROLE NOINHERIT NOREPLICATION NOBYPASSRLS")
            conn.execute("CREATE DATABASE v7_disposable OWNER nexus_inbox_teste TEMPLATE template0")
            conn.execute("REVOKE CONNECT ON DATABASE v7_disposable FROM PUBLIC")
            conn.execute("GRANT CONNECT ON DATABASE v7_disposable TO nexus_v6_runtime")
            identities = conn.execute("SELECT rolname,rolsuper,rolcreatedb,rolcreaterole,rolbypassrls "
                "FROM pg_roles WHERE rolname IN ('nexus_inbox_teste','nexus_v6_runtime') "
                "ORDER BY rolname").fetchall()
            if len(identities) != 2 or any(any(row[1:]) for row in identities):
                raise RuntimeError("LOCAL_APPLICATION_ROLES_MUST_BE_UNPRIVILEGED")
            if conn.execute("SELECT pg_has_role('nexus_v6_runtime','nexus_inbox_teste','MEMBER')").fetchone()[0]:
                raise RuntimeError("RUNTIME_MUST_NOT_INHERIT_OWNER")
        report.update(local_roles_created_before_gate=[OWNER, RUNTIME],
            postgres_roles=identities, tcp_listeners_enabled=False,
            unix_socket_permissions=oct(stat.S_IMODE(socket.stat().st_mode)),
            psycopg_version=psycopg.__version__)
        with psycopg.connect(dsn(OWNER)) as conn:
            if conn.execute("SELECT current_user,session_user,current_database()").fetchone() != (OWNER, OWNER, DATABASE):
                raise RuntimeError("LOCAL_OWNER_IDENTITY_MISMATCH")
        gate_env = dict(env, NEXUS_CATALOG_DATABASE_URL=dsn(OWNER),
                       NEXUS_V6_PRIVATE_DATABASE_URL=dsn(RUNTIME))
        report["status"] = "RUNNING"
        (lab / "local_gate_result.json").write_text(json.dumps(report, indent=2) + "\n")
        gate = run([sys.executable, "-I", str(copied / "run_gate.py"), "--run"],
                   "gate", timeout=180, process_env=gate_env, check=False)
        result_path = copied / "gate_result.json"
        if result_path.is_file():
            report["gate_result"] = json.loads(result_path.read_text())
        else:
            report["gate_blocker"] = gate.stdout.strip()
        report["gate_exit_code"] = gate.returncode
        report["status"] = "PASSED_LOCAL_POSTGRESQL" if (
            gate.returncode == 0 and report.get("gate_result", {}).get("status") == "PASSED"
        ) else "FAILED_OR_INCOMPLETE_LOCAL_POSTGRESQL"
    except Exception as exc:
        report["status"] = "BLOCKED_LOCAL_POSTGRESQL"
        report["error_type"] = type(exc).__name__
        if isinstance(exc, RuntimeError):
            report["reason"] = str(exc)
    finally:
        report["local_server_started"] = started
        report.update(cleanup_cluster(pg_bin, data, run, started))
        if report["status"] == "PASSED_LOCAL_POSTGRESQL" and not report["local_server_stopped"]:
            report["status"] = "LOCAL_TESTS_PASSED_CLEANUP_UNCONFIRMED"
        report["tests_run"] = report.get("gate_result", {}).get("tests_run", 0)
        report["finished_at_utc"] = stamp()
        (lab / "local_gate_result.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
        print(json.dumps(report, ensure_ascii=False))
    return 0 if report["status"] == "PASSED_LOCAL_POSTGRESQL" and report["local_server_stopped"] else 1


if __name__ == "__main__":
    sys.exit(main())
