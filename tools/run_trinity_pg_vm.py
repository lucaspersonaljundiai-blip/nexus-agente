"""Run the pinned Trinity suite against disposable native PostgreSQL in QEMU TCG.

No cloud credentials, Docker daemon, KVM, external listener, paid CI or deployment.
All PostgreSQL data is in guest RAM; this does NOT test power-loss durability.
"""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time

import psycopg

SOURCE_BLOBS = {"nexus_integrado/sql/trinity_test_booking_claim.sql":"516f874529971d28452f82538156d0ce18bbe010","nexus_integrado/tests/test_trinity_booking_boundary.py":"db2072d392262fc557b637e30a005cd7e141f696","nexus_integrado/tests/test_trinity_calendar_adapter.py":"cc228519ac7c2f26d01e87b9187a023f042fa8b2","nexus_integrado/tests/test_trinity_pg_booking_store.py":"1aed3b91c90e8987bc79a77f02f0e9379be4aa82","nexus_integrado/tests/test_trinity_pg_real_optin.py":"56f459e8cd3244fca6b5221f7ef3b1df357a9cf5","nexus_integrado/tests/test_trinity_pg_target_safety.py":"0409207bbd725a449ab4162d9e1caf2c51864bc4","nexus_integrado/trinity_booking_boundary.py":"eaa056a8a783054c0c28dff7c3aa74172137e6a7","nexus_integrado/trinity_calendar_adapter.py":"d60db8dfb813031a307eb95651ff029b6759affe","nexus_integrado/trinity_pg_booking_store.py":"810668aec145bf0b67192271006444eb25126245"}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--package-root', type=Path, required=True)
    parser.add_argument('--vm-dir', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--port', type=int, default=55432)
    args = parser.parse_args()
    if not 1024 <= args.port <= 65535:
        parser.error('Use an unprivileged local port.')
    root, vm, out = (p.resolve() for p in
                     (args.package_root, args.vm_dir, args.output))
    out.mkdir(parents=True, exist_ok=False)
    project = Path(__file__).resolve().parents[1]
    source = project / 'nexus_integrado'
    for name, expected in SOURCE_BLOBS.items():
        data = (project / name).read_bytes()
        actual = hashlib.sha1(b'blob ' + str(len(data)).encode() + b'\0' + data).hexdigest()
        if actual != expected:
            raise SystemExit('Pinned source differs: ' + name)
    report = {'started_at_utc': datetime.now(timezone.utc).isoformat(),
              'source_base': 'ed1396edf5c4d421d163b4da83f135f1fffdc305',
              'mode': 'local-qemu-tcg-postgresql-16-guest-ram',
              'status': 'failed', 'cloud_resources_changed': False,
              'pinned_git_blobs_verified': len(SOURCE_BLOBS),
              'vm_image_sha256': {name: hashlib.sha256((vm / name).read_bytes()).hexdigest()
                                  for name in ['vmlinuz', 'initramfs.cpio.gz']},
              'source_sha256': {str(p.relative_to(project)):
                  hashlib.sha256(p.read_bytes()).hexdigest()
                  for p in sorted(source.rglob('*'))
                  if p.is_file() and p.suffix in ('.py', '.sql')}}
    command = [str(root / 'usr/bin/qemu-system-x86_64'),
        '-L', str(root / 'usr/share/qemu'),
        '-bios', str(root / 'usr/share/seabios/bios-256k.bin'),
        '-machine', 'pc', '-accel', 'tcg,thread=single', '-cpu', 'max',
        '-m', '512', '-smp', '2', '-nodefaults', '-display', 'none',
        '-monitor', 'none', '-serial', 'stdio', '-no-reboot',
        '-netdev', f'user,id=nexus,restrict=on,hostfwd=tcp:127.0.0.1:{args.port}-:5432',
        '-device', 'virtio-net-pci,netdev=nexus,romfile=',
        '-kernel', str(vm / 'vmlinuz'), '-initrd', str(vm / 'initramfs.cpio.gz'),
        '-append', 'console=ttyS0 panic=1 rdinit=/init net.ifnames=0 random.trust_cpu=on']
    env = dict(os.environ,
               LD_LIBRARY_PATH=str(root / 'usr/lib/x86_64-linux-gnu'),
               QEMU_MODULE_DIR=str(root / 'usr/lib/x86_64-linux-gnu/qemu'))
    dsn = (f'host=127.0.0.1 port={args.port} dbname=nexus_trinity_disposable_vm '
           'user=nexus_runner connect_timeout=2')
    process = None
    try:
        with (out / 'vm-console.log').open('w') as console:
            process = subprocess.Popen(command, env=env, stdout=console,
                                       stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
            deadline = time.monotonic() + 180
            while True:
                if process.poll() is not None:
                    raise RuntimeError('VM exited before PostgreSQL was ready; see vm-console.log')
                if 'NEXUS_DISPOSABLE_VM_READY' not in (out / 'vm-console.log').read_text(errors='replace'):
                    if time.monotonic() > deadline:
                        raise TimeoutError('VM bootstrap exceeded 180 seconds')
                    time.sleep(0.25)
                    continue
                try:
                    with psycopg.connect(dsn) as connection:
                        identity = connection.execute('''SELECT version(), current_database(),
                            current_user, rolsuper, rolcreatedb, rolcreaterole, rolreplication
                            FROM pg_roles WHERE rolname=current_user''').fetchone()
                    break
                except psycopg.OperationalError:
                    if time.monotonic() > deadline:
                        raise TimeoutError('PostgreSQL readiness exceeded 180 seconds')
                    time.sleep(0.25)
            if identity[1:3] != ('nexus_trinity_disposable_vm', 'nexus_runner') or any(identity[3:]):
                raise RuntimeError('Unexpected database/role privileges; refused to apply test migration')
            report['server_identity'] = identity
            with psycopg.connect(dsn) as connection:
                connection.execute((source / 'sql/trinity_test_booking_claim.sql').read_text())
            test_env = dict(os.environ, NEXUS_TRINITY_TEST_PG_DSN=dsn,
                            PYTHONPATH='tests:.')
            # Inspect unittest's result directly so a green run with skips fails.
            code = '''import json,sys,unittest
names=['test_trinity_booking_boundary','test_trinity_calendar_adapter',
       'test_trinity_pg_booking_store','test_trinity_pg_target_safety','test_trinity_pg_real_optin']
suite=unittest.defaultTestLoader.loadTestsFromNames(names)
r=unittest.TextTestRunner(verbosity=2).run(suite)
print(json.dumps({'tests':r.testsRun,'failures':len(r.failures),'errors':len(r.errors),
                  'skipped':len(r.skipped),'expectedFailures':len(r.expectedFailures),
                  'unexpectedSuccesses':len(r.unexpectedSuccesses)}))
sys.exit(0 if r.wasSuccessful() and r.testsRun==26 and not r.skipped and not r.expectedFailures else 1)
'''
            run = subprocess.run([sys.executable, '-c', code], cwd=source,
                                 env=test_env, text=True, capture_output=True, timeout=90)
            (out / 'tests.log').write_text(run.stderr + run.stdout)
            report['unittest'] = json.loads(run.stdout.splitlines()[-1])
            report['test_exit_code'] = run.returncode
            report['status'] = 'passed' if run.returncode == 0 else 'failed'
            with psycopg.connect(dsn) as connection:
                report['remaining_synthetic_rows'] = connection.execute(
                    'SELECT count(*) FROM trinity_test_booking_claim').fetchone()[0]
            print(json.dumps(report['unittest']))
    except Exception as error:
        report['error'] = type(error).__name__ + ': ' + str(error)
        raise
    finally:
        if process is not None and process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=10)
        report['vm_stopped'] = process is None or process.poll() is not None
        report['finished_at_utc'] = datetime.now(timezone.utc).isoformat()
        (out / 'result.json').write_text(json.dumps(report, indent=2) + '\n')
    if report['status'] != 'passed':
        raise SystemExit(1)


if __name__ == '__main__':
    main()
