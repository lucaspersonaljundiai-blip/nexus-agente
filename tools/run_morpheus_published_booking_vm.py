"""Execute the thirteen published booking/receipt composition cases in an owned disposable VM.

Reuses Trinity's unchanged QEMU image builder; no cloud/Meta/Google transport.
The original pre-created-cluster CLI and its guards are not modified. This
runner supplies a separately guarded VM database to its public suite factory.
Guest RAM is ephemeral: this is NOT power-loss/restart durability evidence.
"""
import argparse
from datetime import datetime, timezone
import hashlib
import gzip
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
import unittest

import psycopg

PORT = 55443
DBNAME = 'nexus_trinity_disposable_vm'
USER = 'nexus_runner'
OPT_IN = 'morpheus-published-booking-qemu-v1'


def git_blob(data):
    return hashlib.sha1(b'blob ' + str(len(data)).encode() + b'\0' + data).hexdigest()


class VMDatabase:
    def __init__(self, process):
        self.process = process

    def open(self):
        if self.process.poll() is not None:
            raise RuntimeError('Owned disposable VM is not running')
        db = psycopg.connect(host='127.0.0.1', hostaddr='127.0.0.1', port=PORT,
            dbname=DBNAME, user=USER, password='', passfile=os.devnull,
            sslmode='disable', gssencmode='disable', connect_timeout=2,
            options='-c statement_timeout=5000 -c lock_timeout=3000',
            autocommit=False, application_name='morpheus_receipt_vm_fixture')
        try:
            identity = db.execute('''SELECT current_database(), current_user,
                rolsuper, rolcreatedb, rolcreaterole, rolreplication
                FROM pg_roles WHERE rolname=current_user''').fetchone()
            if identity != (DBNAME, USER, False, False, False, False):
                raise RuntimeError('Unexpected database or role privileges')
            expected = {'listen_addresses': '10.0.2.15', 'port': '5432',
                'fsync': 'on', 'synchronous_commit': 'on', 'full_page_writes': 'on',
                'default_transaction_isolation': 'read committed'}
            for key, value in expected.items():
                if db.execute('SHOW ' + key).fetchone()[0] != value:
                    raise RuntimeError('Unexpected guest database setting: ' + key)
            if not 160000 <= int(db.execute('SHOW server_version_num').fetchone()[0]) < 170000:
                raise RuntimeError('Only PostgreSQL 16 is reviewed')
            db.rollback()
            return db
        except BaseException:
            db.close()
            raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--package-root', type=Path, required=True)
    parser.add_argument('--vm-dir', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--opt-in', required=True)
    args = parser.parse_args()
    if args.opt_in != OPT_IN or any(k.startswith('PG') for k in os.environ):
        parser.error('Explicit opt-in and no ambient PostgreSQL settings required')
    project = Path(__file__).resolve().parents[1]
    pins = json.loads((project / 'tools/morpheus_published_booking_vm_sources.json').read_text())
    for path, expected in pins.items():
        if git_blob((project / path).read_bytes()) != expected:
            raise RuntimeError('Pinned source mismatch: ' + path)
    # Fail before spawn if another service already occupies our fixed port.
    with socket.socket() as reservation:
        reservation.bind(('127.0.0.1', PORT))
    root, vm, out = (p.resolve() for p in (args.package_root, args.vm_dir, args.output))
    # Stream to EOF to check gzip trailer/CRC before booting a partial image.
    with gzip.open(vm / 'initramfs.cpio.gz', 'rb') as archive:
        while archive.read(1024 * 1024):
            pass
    out.mkdir(parents=True, exist_ok=False)
    report = {'started_at_utc': datetime.now(timezone.utc).isoformat(),
        'source_commit': 'c2d1646eef5079707abad11f86fe20a087cea07c',
        'candidate_commit': 'ed1396edf5c4d421d163b4da83f135f1fffdc305',
        'builder_commit': 'c24cbafbc31e81ce4d887157c9c5c17d4fa697d7',
        'pinned_blobs': pins, 'status': 'failed', 'mode': 'PostgreSQL16-QEMU-TCG-RAM',
        'external_sends': 0, 'cloud_resources_changed': False,
        'image_sha256': {name: hashlib.sha256((vm / name).read_bytes()).hexdigest()
                         for name in ('vmlinuz', 'initramfs.cpio.gz')}}
    command = [str(root / 'usr/bin/qemu-system-x86_64'),
        '-L', str(root / 'usr/share/qemu'), '-bios', str(root / 'usr/share/seabios/bios-256k.bin'),
        '-machine', 'pc', '-accel', 'tcg,thread=single', '-cpu', 'max',
        '-m', '512', '-smp', '2', '-nodefaults', '-display', 'none',
        '-monitor', 'none', '-serial', 'stdio', '-no-reboot',
        '-netdev', f'user,id=nexus,restrict=on,hostfwd=tcp:127.0.0.1:{PORT}-:5432',
        '-device', 'virtio-net-pci,netdev=nexus,romfile=',
        '-kernel', str(vm / 'vmlinuz'), '-initrd', str(vm / 'initramfs.cpio.gz'),
        '-append', 'console=ttyS0 panic=1 rdinit=/init net.ifnames=0 random.trust_cpu=on']
    env = {'PATH': '/usr/bin:/bin', 'LC_ALL': 'C',
        'LD_LIBRARY_PATH': str(root / 'usr/lib/x86_64-linux-gnu'),
        'QEMU_MODULE_DIR': str(root / 'usr/lib/x86_64-linux-gnu/qemu')}
    process = None
    try:
        with (out / 'vm-console.log').open('w') as console:
            process = subprocess.Popen(command, env=env, stdout=console,
                stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
            database = VMDatabase(process)
            deadline = time.monotonic() + 180
            while True:
                if process.poll() is not None:
                    raise RuntimeError('VM exited before readiness')
                if time.monotonic() > deadline:
                    raise TimeoutError('VM readiness timeout')
                if 'NEXUS_DISPOSABLE_VM_READY' not in (out / 'vm-console.log').read_text(errors='replace'):
                    time.sleep(.25)
                    continue
                try:
                    with database.open() as db:
                        report['server_version'] = db.execute('SELECT version()').fetchone()[0]
                        existing = db.execute("SELECT count(*) FROM pg_namespace WHERE nspname LIKE 'morpheus_receipt_%'").fetchone()[0]
                        if existing:
                            raise RuntimeError('Disposable fixture database must be empty')
                    break
                except psycopg.OperationalError:
                    time.sleep(.25)
            sys.path.insert(0, str(project / 'nexus_integrado'))
            sys.path.insert(0, str(project / 'nexus_integrado/tests'))
            from scripts.morpheus_published_booking_pg_suite import composition_suite, CASE_COUNT
            from unittest.mock import patch
            with (out / 'tests.log').open('w') as log, patch('socket.socket', side_effect=AssertionError('Python network forbidden')):
                result = unittest.TextTestRunner(stream=log, verbosity=2).run(composition_suite(database))
            report['unittest'] = {'tests': result.testsRun, 'failures': len(result.failures),
                'errors': len(result.errors), 'skipped': len(result.skipped)}
            with database.open() as db:
                report['remaining_fixture_schemas'] = db.execute(
                    "SELECT count(*) FROM pg_namespace WHERE nspname LIKE 'morpheus_receipt_%'").fetchone()[0]
            if (result.wasSuccessful() and result.testsRun == CASE_COUNT and not result.skipped
                    and not report['remaining_fixture_schemas']):
                report['status'] = 'passed'
    except Exception as exc:
        # No DSN, provider payload or environment values in the report.
        report['error_type'] = type(exc).__name__
        raise
    finally:
        if process is not None and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=10)
        report['vm_stopped'] = process is not None and process.poll() is not None
        with socket.socket() as probe:
            probe.settimeout(1)
            report['port_closed'] = probe.connect_ex(('127.0.0.1', PORT)) != 0
        if not report['vm_stopped'] or not report['port_closed']:
            report['status'] = 'failed'
        report['finished_at_utc'] = datetime.now(timezone.utc).isoformat()
        (out / 'result.json').write_text(json.dumps(report, indent=2) + '\n')
        print(json.dumps({k: report[k] for k in ('status', 'vm_stopped', 'port_closed')}))
    return 0 if report['status'] == 'passed' else 1


if __name__ == '__main__':
    raise SystemExit(main())
