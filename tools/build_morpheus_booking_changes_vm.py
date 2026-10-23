"""Synthetic booking changes with PostgreSQL (issue 46) in a disposable VM with Unix-socket-only PG.

Reuses the prepared guest tree from build_trinity_pg_vm.py. No GitHub-hosted
environment is impersonated and the original GitHub-only runner is not run.
The explicit synthetic test suite runs inside the guest as the unprivileged
postgres OS user, retaining the private VM and restricted application-role guards.
"""
import argparse
from datetime import datetime, timezone
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import sysconfig


def main():
    parser = argparse.ArgumentParser()
    for name in ['base-guest', 'package-root', 'source-root', 'source-manifest', 'dependencies', 'output']:
        parser.add_argument('--' + name, type=Path, required=True)
    parser.add_argument('--run', action='store_true')
    args = parser.parse_args()
    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=False)
    manifest = json.loads(args.source_manifest.read_text())
    for name, expected in manifest.items():
        rel = Path(name)
        if rel.is_absolute() or '..' in rel.parts or rel.parts[0] not in ('nexus_integrado', '.github'):
            raise ValueError('Invalid source manifest path')
        path = args.source_root / rel
        if path.is_symlink():
            raise ValueError('Source symlink refused')
        data = path.read_bytes()
        if hashlib.sha1(b'blob ' + str(len(data)).encode() + b'\0' + data).hexdigest() != expected:
            raise ValueError('Source Git blob differs: ' + name)
    guest = out / 'guest'
    shutil.copytree(args.base_guest, guest, symlinks=True)
    pyroot = Path(sys.base_prefix).resolve()
    stdlib = Path(sysconfig.get_path('stdlib')).resolve()
    target_lib = guest / 'usr/local/lib/python3.12'
    if sys.version_info[:2] != (3, 12):
        raise ValueError('Python 3.12 required to match the prepared dependencies')
    shutil.copytree(stdlib, target_lib,
                    ignore=shutil.ignore_patterns('site-packages', '__pycache__', 'test', '_tkinter*.so'))
    shutil.copytree(args.dependencies, target_lib / 'site-packages',
                    ignore=shutil.ignore_patterns('__pycache__'))
    for name in manifest:
        target = guest / 'workspace/nexus' / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(args.source_root / name, target)

    def copy_lib(path):
        try:
            target = guest / 'usr/local' / path.relative_to(pyroot)
        except ValueError:
            target = guest / str(path).lstrip('/')
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, target, follow_symlinks=True)

    executable = Path(sys.executable).resolve()
    target = guest / 'usr/local/bin/python3.12'
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(executable, target)
    binaries = [executable, *[p for p in stdlib.glob('lib-dynload/*.so') if not p.name.startswith('_tkinter')], *args.dependencies.rglob('*.so*')]
    for binary in binaries:
        result = subprocess.run(['ldd', str(binary)], capture_output=True, text=True)
        if 'not found' in result.stdout:
            raise RuntimeError(result.stdout)
        for line in result.stdout.splitlines():
            match = re.search(r'(?:=>\s+)?(/\S+)\s+\(', line)
            if match:
                copy_lib(Path(match.group(1)))
    (guest / 'etc/hosts').write_text('127.0.0.1 localhost\n::1 localhost\n')
    (guest / 'etc/nsswitch.conf').write_text('passwd: files\ngroup: files\nhosts: files\n')
    (guest / 'run_changes_tests.py').write_text('''import json,os,pathlib,sys,unittest,psycopg
source=pathlib.Path('/workspace/nexus/nexus_integrado')
sys.path[:0]=[str(source),str(source/'tests')]
assert os.geteuid()!=0
assert sorted(p.name for p in pathlib.Path('/sys/class/net').iterdir())==['lo']
assert not any(k.startswith('PG') for k in os.environ)
os.environ['NEXUS_MORPHEUS_CHANGES_TESTS']='morpheus-booking-changes-private-vm-v1'
from scripts.morpheus_booking_changes_pg_suite import connect,ChangePGTests,CASE_COUNT
from scripts.morpheus_change_confirmation_pg_suite import confirmation_suite,CASE_COUNT as CONFIRMATION_CASE_COUNT
with connect(True) as db:
    version=db.execute('SHOW server_version').fetchone()[0]
    print('NEXUS_CHANGES_ENV='+json.dumps(dict(postgres_version=version,python=sys.version.split()[0],psycopg=psycopg.__version__,uid=os.geteuid(),interfaces=['lo'])),flush=True)
suite=unittest.TestSuite([unittest.defaultTestLoader.loadTestsFromTestCase(ChangePGTests),confirmation_suite()])
result=unittest.TextTestRunner(verbosity=2).run(suite)
summary=dict(tests=result.testsRun,errors=len(result.errors),failures=len(result.failures),skipped=len(result.skipped))
print(json.dumps(summary,sort_keys=True),flush=True)
code=0 if result.wasSuccessful() and result.testsRun==46 and CASE_COUNT==29 and CONFIRMATION_CASE_COUNT==17 and not result.skipped else 1
print('NEXUS_CHANGES_REAL_PG_EXIT='+str(code),flush=True)
with connect(True) as db:
    remaining=db.execute("SELECT count(*) FROM pg_namespace WHERE nspname IN ('morpheus_changes_v1','morpheus_confirmation_v1')").fetchone()[0]
    print('NEXUS_CHANGES_REMAINING_SCHEMA='+str(remaining),flush=True)
    assert remaining==0
raise SystemExit(code)
''')
    (guest / 'init').write_text('''#!/bin/sh
export PATH=/bin:/usr/lib/postgresql/16/bin:/usr/local/bin
export LD_LIBRARY_PATH=/usr/local/lib:/usr/lib/x86_64-linux-gnu:/lib/x86_64-linux-gnu
export PYTHONHOME=/usr/local LC_ALL=C TZ=UTC
mount -t proc proc /proc
mount -t sysfs sysfs /sys
mount -t devtmpfs devtmpfs /dev
mount -t tmpfs tmpfs /tmp
chmod 1777 /tmp
ifconfig lo 127.0.0.1 up
mkdir -p /data/pg-local-lab/socket /data/pg-local-lab/install
echo nexus-oauth-local-lab-v1 > /data/pg-local-lab/LOCAL_SYNTHETIC_ONLY
chown -R 1000:1000 /data /var/run/postgresql
chmod 700 /data/pg-local-lab /data/pg-local-lab/socket
su -s /bin/sh postgres -c 'initdb -D /data/pg-local-lab/data --locale=C --encoding=UTF8 --auth-local=trust --auth-host=reject -U postgres' || poweroff -f
cat >> /data/pg-local-lab/data/postgresql.conf <<'PGCONF'
listen_addresses = ''
port = 55439
unix_socket_directories = '/data/pg-local-lab/socket'
unix_socket_permissions = 0700
max_connections = 40
shared_buffers = '32MB'
fsync = on
synchronous_commit = on
jit = off
log_statement = 'none'
log_min_error_statement = 'panic'
PGCONF
su -s /bin/sh postgres -c 'pg_ctl -D /data/pg-local-lab/data -l /data/server.log -w start' || { cat /data/server.log; poweroff -f; }
su -s /bin/sh postgres -c "psql -h /data/pg-local-lab/socket -p 55439 -U postgres -d postgres -v ON_ERROR_STOP=1 -c \\\"CREATE DATABASE nexus_oauth_lab;\\\" -c \\\"CREATE ROLE nexus_oauth_test_app LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;\\\"" || poweroff -f
su -s /bin/sh postgres -c 'python3.12 /run_changes_tests.py'
code=$?
echo NEXUS_CHANGES_VM_EXIT=$code
su -s /bin/sh postgres -c 'pg_ctl -D /data/pg-local-lab/data -m fast -w stop'
echo NEXUS_CHANGES_PG_STOP=$?
poweroff -f
''')
    (guest / 'init').chmod(0o755)
    with gzip.open(out / 'initramfs.cpio.gz', 'wb', compresslevel=1) as archive:
        def entry(name, mode, data=b'', ino=1):
            encoded = name.encode() + b'\0'
            fields = [ino, mode, 0, 0, 1, 0, len(data), 0, 0, 0, 0, len(encoded), 0]
            header = b'070701' + b''.join(f'{v:08x}'.encode() for v in fields)
            archive.write(header + encoded)
            archive.write(b'\0' * (-(len(header) + len(encoded)) % 4))
            archive.write(data)
            archive.write(b'\0' * (-len(data) % 4))
        for index, path in enumerate(sorted(guest.rglob('*')), 1):
            info = path.lstat()
            data = os.readlink(path).encode() if path.is_symlink() else (
                path.read_bytes() if path.is_file() else b'')
            entry(str(path.relative_to(guest)), info.st_mode, data, index)
        entry('TRAILER!!!', stat.S_IFREG)
    if not args.run:
        print(out / 'initramfs.cpio.gz')
        return
    root = args.package_root.resolve()
    env = dict(os.environ, LD_LIBRARY_PATH=str(root / 'usr/lib/x86_64-linux-gnu'),
               QEMU_MODULE_DIR=str(root / 'usr/lib/x86_64-linux-gnu/qemu'))
    command = [str(root / 'usr/bin/qemu-system-x86_64'), '-L', str(root / 'usr/share/qemu'),
        '-bios', str(root / 'usr/share/seabios/bios-256k.bin'), '-machine', 'pc',
        '-accel', 'tcg,thread=single', '-cpu', 'max', '-m', '1536', '-smp', '2',
        '-nic', 'none', '-nodefaults', '-display', 'none', '-monitor', 'none', '-serial', 'stdio',
        '-no-reboot', '-kernel', str(root / 'boot/vmlinuz-6.8.0-138-generic'),
        '-initrd', str(out / 'initramfs.cpio.gz'),
        '-append', 'console=ttyS0 panic=1 rdinit=/init random.trust_cpu=on']
    report = dict(started_at_utc=datetime.now(timezone.utc).isoformat(),
                  source_git_blobs_verified=len(manifest), mode='local-vm-unix-socket-pg16',
                  cloud_resources_changed=False, status='failed',
                  source_base_sha='f6e9edecea05a98d1843160ccf96b6b5add0c68b',
                  command=command, initramfs_sha256=hashlib.sha256((out/'initramfs.cpio.gz').read_bytes()).hexdigest())
    with (out / 'console.log').open('w') as console:
        process = subprocess.Popen(command, env=env, stdout=console,
                                   stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
        try:
            code = process.wait(timeout=300)
            log = (out / 'console.log').read_text(errors='replace')
            report.update(qemu_exit=code,
                
                postgres_passed='NEXUS_CHANGES_REAL_PG_EXIT=0' in log)
            summaries=[json.loads(line) for line in log.splitlines() if line.startswith('{') and '"tests"' in line]
            report.update(summaries=summaries,
                postgres_stopped='NEXUS_CHANGES_PG_STOP=0' in log,
                fixture_schema_removed='NEXUS_CHANGES_REMAINING_SCHEMA=0' in log)
            for line in log.splitlines():
                if line.startswith('NEXUS_CHANGES_ENV='):
                    report['environment']=json.loads(line.split('=',1)[1])
            exact=summaries==[dict(tests=n,errors=0,failures=0,skipped=0) for n in (46,)]
            if code == 0 and exact and report['postgres_stopped'] and report['fixture_schema_removed'] and report['postgres_passed'] and 'NEXUS_CHANGES_VM_EXIT=0' in log:
                report['status'] = 'passed'
        finally:
            if process.poll() is None:
                process.terminate()
                try: process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill(); process.wait(timeout=10)
            report['vm_stopped'] = process.poll() is not None
            report['finished_at_utc'] = datetime.now(timezone.utc).isoformat()
            (out / 'result.json').write_text(json.dumps(report, indent=2) + '\n')
    print(json.dumps(report))
    if report['status'] != 'passed':
        raise SystemExit(1)


if __name__ == '__main__':
    main()
