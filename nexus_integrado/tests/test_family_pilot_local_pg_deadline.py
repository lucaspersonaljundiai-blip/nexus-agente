"""Opt-in, disposable PostgreSQL 16 proof for PR101 HEAD 907d4a2.

Prerequisites ALREADY installed: postgres/initdb/pg_ctl and psycopg (v3).
No install, remote DSN, network listener, provider or operational TTL is used.
Run from nexus_integrado:
  python tests/test_family_pilot_local_pg_deadline.py --run-local
Contract-only (NOT PostgreSQL evidence):
  python -m unittest discover -s tests -p test_family_pilot_local_pg_deadline.py

Creates its own /tmp cluster with a private Unix socket, then stops/removes it.
A failed stop retains the directory and raises instead of deleting live data.
Two scenarios: actual INSERT lock wait crossing offer expiry, and timely success.
Validates the real pinned _patient_turn; observes pg_blocking_pids, INSERT
rowcount and rollback; commits an independent marker to prove outer work survives.
This proves the post-INSERT checkpoint, NOT a deadline guarantee through COMMIT.
"""
from contextlib import contextmanager
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from nexus_adaptacao import family_pilot_pg as pilot
from nexus_adaptacao import family_pilot_window as window

EXPECTED_BLOB = "3207d0ca9b5c54a5bd2cb3c6b5120a7617c50aaf"
FIXTURE_KEY = b"local-only-deadline-fixture-not-a-real-secret"
PORT = 55447


def preflight():
    if not __debug__:
        raise RuntimeError("Run without -O: acceptance assertions must remain enabled")
    if any(name.startswith("PG") for name in os.environ):
        raise RuntimeError("Ambient PostgreSQL settings forbidden; no DSN is accepted")
    raw = Path(pilot.__file__).read_bytes()
    blob = hashlib.sha1(b"blob " + str(len(raw)).encode() + b"\0" + raw).hexdigest()
    if blob != EXPECTED_BLOB:
        raise RuntimeError("Real family_pilot_pg source does not match reviewed PR101 blob")
    tools = {}
    for name in ("postgres", "initdb", "pg_ctl"):
        candidate = shutil.which(name)
        if candidate is None:
            candidate = next((str(p) for p in sorted(Path('/usr/lib/postgresql').glob('16/bin/' + name)) if p.is_file()), None)
        if candidate is None:
            raise RuntimeError("Local prerequisite missing: " + name + " (no installation attempted)")
        tools[name] = candidate
    if importlib.util.find_spec("psycopg") is None:
        raise RuntimeError("Local prerequisite missing: psycopg v3 (no installation attempted)")
    if os.geteuid() == 0:
        raise RuntimeError("Run disposable PostgreSQL as a non-root user")
    return tools


def command(args, timeout=20):
    result = subprocess.run(args, capture_output=True, timeout=timeout, check=False)
    if result.returncode:
        # Do not expose unbounded command output or ambient credentials.
        raise RuntimeError(Path(args[0]).name + " failed with exit " + str(result.returncode))


@contextmanager
def local_cluster():
    tools = preflight()  # Must precede directory creation, processes or connection.
    root = Path(tempfile.mkdtemp(prefix="nxdeadline-", dir="/tmp"))
    data, socket = root / "data", root / "s"
    socket.mkdir(mode=0o700)
    attempted_start = False
    stopped = False
    try:
        command([tools["initdb"], "-D", str(data), "--no-locale", "--encoding=UTF8",
                 "--auth-local=trust", "--auth-host=reject", "--username=nexus_deadline_fixture"])
        with (data / "postgresql.conf").open("a") as f:
            f.write("\nlisten_addresses = ''\nunix_socket_directories = '" + str(socket) +
                    "'\nunix_socket_permissions = 0700\nport = " + str(PORT) + "\n")
        attempted_start = True
        command([tools["pg_ctl"], "-D", str(data), "-l", str(root / "server.log"), "-w", "-t", "15", "start"])
        import psycopg
        def connect():
            return psycopg.connect(host=str(socket), port=PORT, dbname="postgres",
                user="nexus_deadline_fixture", connect_timeout=3,
                options="-c statement_timeout=15000 -c lock_timeout=12000")
        yield connect, data
    finally:
        if attempted_start:
            status = subprocess.run([tools["pg_ctl"], "-D", str(data), "status"], capture_output=True, timeout=5)
            if status.returncode == 3:
                stopped = True
            elif status.returncode == 0:
                try:
                    command([tools["pg_ctl"], "-D", str(data), "-m", "immediate", "-w", "-t", "10", "stop"], timeout=15)
                    stopped = True
                except Exception as exc:
                    raise RuntimeError("Cluster stop failed; retained " + str(root)) from exc
            else:
                raise RuntimeError("Cluster status uncertain; retained " + str(root))
        else:
            stopped = True
        if stopped:
            shutil.rmtree(root)


class ObservedCursor:
    def __init__(self, cursor):
        self.cursor, self.statements = cursor, []
    def __getattr__(self, name):
        return getattr(self.cursor, name)
    def execute(self, sql, args=()):
        result = self.cursor.execute(sql, args)
        self.statements.append((sql.strip(), self.cursor.rowcount))
        return result


def wait_until(predicate, timeout, message):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if predicate():
            return
        time.sleep(0.05)
    raise AssertionError(message)


def scenario(blocker, worker, *, expired):
    clinic = "fixture-expired" if expired else "fixture-timely"
    contact = "fixture-contact"
    ttl = 8 if expired else 60  # test timing only, never operational policy
    with worker.cursor() as cur:
        cur.execute("INSERT INTO nexus_family_pilot_contacts VALUES (%s,%s,'PAI',TRUE)", (clinic, contact))
        cur.execute("""WITH instant AS MATERIALIZED (SELECT CLOCK_TIMESTAMP() AS t)
            INSERT INTO nexus_family_pilot_window(clinic_id,opens_at,closes_at)
            SELECT %s,t-INTERVAL '10 seconds',t-INTERVAL '10 seconds'+INTERVAL '5 minutes'
            FROM instant""", (clinic,))
        cur.execute("INSERT INTO nexus_family_pilot_sessions(clinic_id,contact_digest,stage,motive,visit_kind) VALUES (%s,%s,'exams','fixture','first')", (clinic, contact))
        pilot._patient_turn(cur, clinic, contact, "2", offer_ttl_seconds=ttl, digest_key=FIXTURE_KEY)
        cur.execute("SELECT offer_snapshot FROM nexus_family_pilot_sessions WHERE clinic_id=%s AND contact_digest=%s", (clinic, contact))
        offer = json.loads(cur.fetchone()[0]); slot = offer["options"][1][0]
        pilot._patient_turn(cur, clinic, contact, pilot._offer_code(offer, slot, "select", FIXTURE_KEY),
            input_kind="list_reply", offer_ttl_seconds=ttl, digest_key=FIXTURE_KEY)
    worker.commit()
    blocker.execute("INSERT INTO nexus_family_pilot_bookings(clinic_id,slot_id,contact_digest,role,motive,visit_kind,exams) VALUES (%s,%s,'blocking-contact','PAI','fixture','first','no')", (clinic, slot))
    blocker_pid = blocker.info.backend_pid; worker_pid = worker.info.backend_pid
    result = {}; errors = []
    def attempt():
        try:
            worker.execute("INSERT INTO outer_work VALUES (%s)", (clinic,))
            with worker.cursor() as real:
                observed = ObservedCursor(real)
                result["reply"] = pilot._patient_turn(observed, clinic, contact,
                    pilot._offer_code(offer, slot, "confirm", FIXTURE_KEY),
                    input_kind="button_reply", offer_ttl_seconds=ttl,
                    digest_key=FIXTURE_KEY, enforce_window=True)
                result["statements"] = observed.statements
            worker.commit()  # Only disposable DB; proves preserved outer work.
        except BaseException as exc:
            worker.rollback(); errors.append(exc)
    thread = threading.Thread(target=attempt, daemon=True)
    thread.start()
    try:
        def is_waiting_on_insert():
            blocker.execute("SELECT pg_stat_clear_snapshot()")
            row = blocker.execute("SELECT wait_event_type,pg_blocking_pids(pid),query FROM pg_stat_activity WHERE pid=%s", (worker_pid,)).fetchone()
            return bool(row and row[0] == 'Lock' and blocker_pid in row[1]
                        and row[2].lstrip().startswith('INSERT INTO nexus_family_pilot_bookings'))
        wait_until(is_waiting_on_insert, 4, "No observed real INSERT lock wait")
        result["lock_observed"] = True
        if expired:
            wait_until(lambda: blocker.execute("SELECT CLOCK_TIMESTAMP() >= %s::timestamptz", (offer["expires"],)).fetchone()[0], 10, "Offer did not expire on DB clock")
        blocker.rollback()  # Releases actual unique-index conflict, without row.
        thread.join(timeout=8)
        if thread.is_alive():
            raise AssertionError("Worker failed to finish after lock release")
        if errors:
            raise errors[0]
        statements = result["statements"]
        assert any(sql.startswith("INSERT INTO nexus_family_pilot_bookings") and count == 1 for sql, count in statements), "INSERT did not succeed before post-wait decision"
        rolled_back = any(sql == 'ROLLBACK TO SAVEPOINT nexus_family_slot_claim' for sql, _ in statements)
        assert rolled_back == expired
        assert blocker.execute("SELECT COUNT(*) FROM outer_work WHERE marker=%s", (clinic,)).fetchone()[0] == 1
        assert blocker.execute("SELECT COUNT(*) FROM nexus_family_pilot_bookings WHERE clinic_id=%s", (clinic,)).fetchone()[0] == (0 if expired else 1)
        assert ('CONFIRMADA' in result['reply']) == (not expired)
        blocker.rollback()
        return {"scenario": "expired_during_insert_wait" if expired else "before_deadline",
                "insert_lock_observed": True, "insert_returned_one": True,
                "claim_rolled_back": rolled_back, "outer_work_committed": True}
    finally:
        blocker.rollback()
        if thread.is_alive():
            worker.cancel()
            thread.join(timeout=5)
            if thread.is_alive():
                raise RuntimeError("Worker did not stop; cluster cleanup must terminate it")


def run_local():
    with local_cluster() as (connect, data):
        blocker = connect(); worker = connect()
        try:
            assert blocker.execute("SHOW listen_addresses").fetchone()[0] == ''
            assert blocker.execute("SELECT inet_server_addr() IS NULL").fetchone()[0]
            assert Path(blocker.execute("SHOW data_directory").fetchone()[0]).resolve() == data.resolve()
            version = int(blocker.execute("SHOW server_version_num").fetchone()[0])
            if not 160000 <= version < 170000:
                raise RuntimeError("This acceptance harness requires PostgreSQL 16")
            blocker.execute(pilot._SESSION_SQL); blocker.execute(pilot._BOOKING_SQL)
            window.bootstrap(blocker.cursor())
            blocker.execute("CREATE TABLE nexus_family_pilot_contacts(clinic_id TEXT,contact_digest TEXT,role TEXT,consent_confirmed BOOLEAN,PRIMARY KEY(clinic_id,contact_digest))")
            blocker.execute("CREATE TABLE outer_work(marker TEXT PRIMARY KEY)")
            blocker.commit()
            results = [scenario(blocker, worker, expired=True), scenario(blocker, worker, expired=False)]
        finally:
            blocker.close(); worker.close()
    print(json.dumps({"postgres_real_executed": True, "server_version_num": version,
                      "module_blob": EXPECTED_BLOB, "cluster_stopped_and_removed": True,
                      "results": results}, sort_keys=True))


class HarnessGuardTests(unittest.TestCase):
    def test_ambient_settings_rejected_before_any_process(self):
        with patch.dict(os.environ, {"PGHOST": "remote.invalid"}), patch.object(subprocess, "run") as run:
            with self.assertRaisesRegex(RuntimeError, "Ambient"):
                preflight()
            run.assert_not_called()
    def test_changed_source_rejected_before_process_or_binary_lookup(self):
        # Preserve the original acceptance pin: newer code inherits NO PG proof.
        with patch.dict(os.environ, {}, clear=True), patch.object(hashlib, "sha1") as digest, patch.object(shutil, "which") as which, patch.object(subprocess, "run") as run:
            digest.return_value.hexdigest.return_value = "0" * 40
            with self.assertRaisesRegex(RuntimeError, "does not match reviewed"):
                preflight()
            which.assert_not_called()
            run.assert_not_called()

    def test_missing_binary_is_error_not_real_pass(self):
        # Unit-isolate the binary guard, NOT a real matching-source/PG claim.
        with patch.dict(os.environ, {}, clear=True), patch.object(hashlib, "sha1") as digest, patch.object(shutil, "which", return_value=None), patch.object(Path, "glob", return_value=[]):
            digest.return_value.hexdigest.return_value = EXPECTED_BLOB
            with self.assertRaisesRegex(RuntimeError, "missing: postgres"):
                preflight()


if __name__ == '__main__':
    if sys.argv[1:] != ['--run-local']:
        raise SystemExit('Explicit --run-local required; no database was started')
    try:
        run_local()
    except (RuntimeError, AssertionError) as exc:
        print('NOT PASSED: ' + str(exc), file=sys.stderr)
        raise SystemExit(2)
