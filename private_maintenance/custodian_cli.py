"""Private finite main-thread entrypoint. Default is read-only; never provisions.

Manifest is private deployment input, NOT approval. Existing protected DB approval
and exact current policies/configuration are required independently on every run.
No secrets are accepted on argv or loaded from files. No child process is spawned.
"""
import argparse
from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import secrets
import stat
import sys
import threading

# This script resolves only its own reviewed package, not the working directory.
ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / 'supplied'))
sys.path.insert(0, str(ROOT.parent / 'nexus_integrado'))
import common
from concrete_wiring import PrivateRuntimeWiring, implementation_digest
from nexus_adaptacao.google_oauth_pg_storage import _unique_object

FIELDS = {'run_id', 'custodian_nonce', 'approved_by', 'code_hash',
          'deployment_ref', 'python_executable'}


def load_manifest(path):
    path = Path(path).absolute()
    parent = path.parent.stat()
    if parent.st_uid != os.geteuid() or parent.st_mode & 0o077:
        raise PermissionError('Private manifest directory required')
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        meta = os.fstat(fd)
        if (not stat.S_ISREG(meta.st_mode) or meta.st_uid != os.geteuid()
                or stat.S_IMODE(meta.st_mode) != 0o600 or meta.st_size > 16384):
            raise PermissionError('Private manifest custody required')
        with os.fdopen(fd, 'r', encoding='utf-8', closefd=False) as stream:
            data = json.load(stream, object_pairs_hook=_unique_object)
    finally:
        os.close(fd)
    if (type(data) is not dict or set(data) != FIELDS
            or any(type(v) is not str or not v or len(v) > 512 for v in data.values())):
        raise PermissionError('Exact deployment manifest required')
    if data['python_executable'] != str(Path(sys.executable).resolve()):
        raise PermissionError('Deployment executable mismatch')
    if data['code_hash'] != implementation_digest():
        raise PermissionError('Deployment implementation mismatch')
    return data


@contextmanager
def exclusive_process(manifest_path):
    # Fixed sibling lock: all runs sharing this private deployment directory
    # exclude one another. It is never removed (avoids unlink/flock races).
    path = Path(manifest_path).absolute().parent / '.custodian.lock'
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        meta = os.fstat(fd)
        if (not stat.S_ISREG(meta.st_mode) or meta.st_uid != os.geteuid()
                or stat.S_IMODE(meta.st_mode) != 0o600 or meta.st_nlink != 1):
            raise PermissionError('Private process lock custody required')
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        os.close(fd)


def execute(manifest, *, run=False, env, changes_enabled=False):
    if type(run) is not bool or threading.current_thread() is not threading.main_thread():
        raise PermissionError('Private main-thread invocation required')
    # Metadata DSN must pass existing strict private host/db/user/TLS checks.
    dsn, user, fields = common.configuration(env)
    payload = common.fixed.payload_from_env(env)
    if any(payload[k] != value for k, value in fields.items()):
        raise PermissionError('Private binding mismatch')
    connect = lambda: common.connect_private(dsn, readonly=not run)
    deps, vault, store = common.dependencies(env, dsn, connect)
    wiring = PrivateRuntimeWiring(connect=connect, deps=deps, vault=vault,
        store=store, payload=payload, user=user,
        client_id=env['NEXUS_GOOGLE_CLIENT_ID'], env=env,
        run_id=manifest['run_id'], custodian_nonce=manifest['custodian_nonce'],
        approved_by=manifest['approved_by'], code_hash=manifest['code_hash'],
        deployment_ref=manifest['deployment_ref'],
        allow_approved_profile=True, changes_enabled=changes_enabled, enabled=True)
    if run:
        return wiring.run(enabled=True)
    # No FOR SHARE/UPDATE, gate heartbeat, claim, policy CAS or provider exchange.
    # observe=True does NOT pretend credential owner locks are absent.
    with wiring._connection() as conn, conn.cursor() as cur:
        cur.execute('SHOW transaction_read_only')
        if cur.fetchone() != ('on',):
            raise PermissionError('Read-only preflight required')
        approved = wiring._approval(cur, secrets.token_hex(32), locking=False)
        wiring._capture(cur, approved, observe=True, readonly=True)
    return {'status': 'READ_ONLY_BINDINGS_VALIDATED_NOT_READY'}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source-binding', type=Path, help='Separately verified remote source inventory; not run approval')
    parser.add_argument('--manifest', required=True, help='Private 0600 deployment manifest; no secrets on argv')
    parser.add_argument('--run', action='store_true', help='Explicit finite mutation/refresh opt-in; requires DB approval')
    parser.add_argument('--include-changes', action='store_true', help='Require CANCEL/PATCH journals and preserve separate policy flags; grants no permission')
    args = parser.parse_args(argv)
    try:
        if (os.environ.get('RENDER_SERVICE_ID') and os.environ.get('RENDER_GIT_COMMIT')!='254b9dc0b6392da935e317bbfe8b58e2bf3c8105' and args.source_binding is None):
            raise PermissionError('Current Render source binding required')
        if args.source_binding is not None:
            from source_binding import verify_source_binding
            with args.source_binding.open(encoding='utf-8') as binding_file:
                binding=json.load(binding_file,object_pairs_hook=_unique_object)
            verify_source_binding(ROOT.parent,binding,deployment_commit=os.environ.get('RENDER_GIT_COMMIT'))
        manifest = load_manifest(args.manifest)
        with exclusive_process(args.manifest):
            result = execute(manifest, run=args.run, env=dict(os.environ), changes_enabled=args.include_changes)
        # Fixed status only: never serialize exceptions, env, payload, or tokens.
        status = result.get('status') if type(result) is dict else None
        if status == 'READ_ONLY_BINDINGS_VALIDATED_NOT_READY':
            print(status); return 0
        if status == 'FINITE_RUN_ENDED':
            print(status); return 0
        print('STOPPED_RECONCILIATION_REQUIRED_NO_RETRY'); return 2
    except Exception:
        print('DENIED_PRIVATE_CUSTODY_OR_APPROVAL'); return 2


if __name__ == '__main__':
    raise SystemExit(main())
