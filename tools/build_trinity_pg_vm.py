"""Build an ephemeral PostgreSQL 16 VM from locally extracted Ubuntu packages.

This is test infrastructure only. It never downloads packages, uses KVM, opens
external ports, reads Render secrets, or connects to a hosted database.
Requires qemu-system-x86_64, a Linux kernel with built-in virtio-net, busybox-static,
PostgreSQL 16 binaries/share files, and their libraries in --package-root.
"""
import argparse
import gzip
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--package-root', type=Path, required=True)
    p.add_argument('--output', type=Path, required=True)
    p.add_argument('--kernel', default='6.8.0-138-generic')
    args = p.parse_args()
    root, out = args.package_root.resolve(), args.output.resolve()
    out.mkdir(parents=True, exist_ok=True)
    guest = out / 'guest'
    if guest.exists():
        raise SystemExit('Use a fresh output directory; existing guest is preserved.')
    guest.mkdir()
    env = dict(os.environ, LD_LIBRARY_PATH=str(root / 'usr/lib/x86_64-linux-gnu'))

    def copy(source, target):
        dest = guest / target.lstrip('/')
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, dest, follow_symlinks=True)

    seen = set()
    def binary(source, target):
        copy(source, target)
        if source in seen:
            return
        seen.add(source)
        result = subprocess.run(['ldd', str(source)], env=env, text=True,
                                capture_output=True)
        if 'not found' in result.stdout:
            raise SystemExit(result.stdout)
        for line in result.stdout.splitlines():
            match = re.search(r'(?:=>\s+)?(/\S+)\s+\(', line)
            if match:
                lib = Path(match.group(1))
                try:
                    target_lib = '/' + str(lib.relative_to(root))
                except ValueError:
                    target_lib = str(lib)
                copy(lib, target_lib)

    busybox = root / 'usr/bin/busybox'
    copy(busybox, '/bin/busybox')
    for name in ['sh', 'mount', 'mkdir', 'chmod', 'chown', 'su', 'sleep',
                 'ifconfig', 'cat', 'poweroff']:
        (guest / 'bin' / name).symlink_to('busybox')
    for name in ['postgres', 'initdb', 'pg_ctl', 'psql']:
        binary(root / 'usr/lib/postgresql/16/bin' / name,
               '/usr/lib/postgresql/16/bin/' + name)
    for name in ['plpgsql.so', 'dict_snowball.so']:
        binary(root / 'usr/lib/postgresql/16/lib' / name,
               '/usr/lib/postgresql/16/lib/' + name)
    shutil.copytree(root / 'usr/share/postgresql/16',
                    guest / 'usr/share/postgresql/16')
    shutil.copytree('/usr/share/zoneinfo', guest / 'usr/share/zoneinfo')
    for directory in ['dev', 'proc', 'sys', 'tmp', 'run', 'data', 'etc',
                      'var/run/postgresql']:
        (guest / directory).mkdir(parents=True, exist_ok=True)
    (guest / 'etc/passwd').write_text(
        'root:x:0:0:root:/root:/bin/sh\npostgres:x:1000:1000:PostgreSQL:/data:/bin/sh\n')
    (guest / 'etc/group').write_text('root:x:0:\npostgres:x:1000:\n')
    (guest / 'init').write_text('''#!/bin/sh
export PATH=/bin:/usr/lib/postgresql/16/bin
export LD_LIBRARY_PATH=/usr/lib/x86_64-linux-gnu:/lib/x86_64-linux-gnu
export LC_ALL=C TZ=UTC
mount -t proc proc /proc
mount -t sysfs sysfs /sys
mount -t devtmpfs devtmpfs /dev
mount -t tmpfs tmpfs /tmp
chmod 1777 /tmp
ifconfig lo 127.0.0.1 up
ifconfig eth0 10.0.2.15 netmask 255.255.255.0 up
chown 1000:1000 /data /var/run/postgresql
chmod 700 /data
su -s /bin/sh postgres -c 'initdb -D /data/pg --locale=C --encoding=UTF8 -A trust -U nexus_test' || poweroff -f
cat >> /data/pg/postgresql.conf <<'PGCONF'
listen_addresses = '10.0.2.15'
port = 5432
unix_socket_directories = '/var/run/postgresql'
fsync = on
synchronous_commit = on
full_page_writes = on
jit = off
max_connections = 24
shared_buffers = '32MB'
PGCONF
cat >> /data/pg/pg_hba.conf <<'PGHBA'
host nexus_trinity_disposable_vm nexus_runner 10.0.2.2/32 trust
PGHBA
su -s /bin/sh postgres -c 'pg_ctl -D /data/pg -l /data/postgres.log -w start' || { cat /data/postgres.log; poweroff -f; }
su -s /bin/sh postgres -c "psql -U nexus_test -d postgres -v ON_ERROR_STOP=1 -c \\\"CREATE ROLE nexus_runner LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION;\\\" -c \\\"CREATE DATABASE nexus_trinity_disposable_vm OWNER nexus_runner;\\\"" || poweroff -f
echo NEXUS_DISPOSABLE_VM_READY
while true; do sleep 30; done
''')
    (guest / 'init').chmod(0o755)

    # Emit newc directly: no privileged mounts or device-node creation on host.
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
    shutil.copy2(root / 'boot' / ('vmlinuz-' + args.kernel), out / 'vmlinuz')
    print(out / 'initramfs.cpio.gz')


if __name__ == '__main__':
    main()
