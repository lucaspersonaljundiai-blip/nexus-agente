"""Dedicated operator login lab: 329 offline + 12 REAL PostgreSQL cases.

Derived isolated lifecycle from run_oauth_pg_lab.py; that shared runner is unchanged.
No Google provider, deploy, artifacts, external DSN or automatic retry.

Not run locally: this executor cannot start the required PG server. The guards
are tested with fakes. Running remotely needs explicit CI/quota authorization.
"""
from __future__ import annotations
import json
import os
from pathlib import Path
import re
import subprocess
import sys

PG_BIN = Path('/usr/lib/postgresql/16/bin')
DB = 'nexus_oauth_lab'
ROLE = 'nexus_oauth_test_app'
MARKER = 'nexus-oauth-local-lab-v1'
INTEGRATED = Path(__file__).resolve().parents[1]
OFFLINE_MODULES = ('test_google_oauth_backend_http', 'test_google_oauth_pg_storage', 'test_google_oauth_pg_preflight', 'test_google_oauth_readonly_preflight', 'test_google_oauth_callback_offline', 'test_google_oauth_official_exchange', 'test_google_oauth_identity', 'test_google_oauth_identity_http', 'test_google_oauth_identity_pg_guard', 'test_oauth_pg_lab_runner', 'test_google_oauth_operator_session', 'test_google_oauth_composition', 'test_google_operator_login', 'test_google_operator_login_http', 'test_google_operator_login_pg', 'test_google_operator_login_pg_real_guard', 'test_operator_login_pg_lab_runner', 'test_google_operator_runtime', 'test_google_operator_login_wsgi_response_fault', 'test_google_operator_smoke_wsgi')
PG_MODULES = ('test_google_operator_login_pg_real',)


def validate_environment(env, *, uid, temp_path):
    if (env.get('GITHUB_ACTIONS') != 'true' or env.get('RUNNER_ENVIRONMENT') != 'github-hosted'
            or env.get('RUNNER_OS') != 'Linux' or uid == 0):
        raise RuntimeError('Dedicated non-root GitHub-hosted Linux runner required')
    if any(k.startswith('PG') or k.startswith('NEXUS_PG_') for k in env):
        raise RuntimeError('Ambient PostgreSQL connection configuration forbidden')
    raw = env.get('RUNNER_TEMP', '')
    root = Path(raw)
    if (not raw or not root.is_absolute() or root.is_symlink() or
            root != root.resolve() or root.resolve() != temp_path or not root.is_dir() or
            root.stat().st_uid != uid or len(str(root)) > 55 or
            re.fullmatch(r'/[A-Za-z0-9_./-]+', str(root)) is None):
        raise RuntimeError('Owned short absolute runner temporary directory required')
    lab = root/'pg-local-lab'
    if lab.exists() or lab.is_symlink():
        raise RuntimeError('Refusing to reuse or delete an existing laboratory')
    return lab


def child_environment(env, lab):
    clean = dict(env)
    clean.update(NEXUS_PG_REAL_TESTS='local-synthetic-only',
                 NEXUS_PG_OPERATOR_LOGIN_TESTS='local-synthetic-operator-login-only', NEXUS_PG_TEST_ROOT=str(lab),
                 PYTHONPATH=str(INTEGRATED/'tests')+os.pathsep+str(INTEGRATED))
    return clean


def command(argv, env, *, input_text=None, require_success=True):
    # Fixed argument arrays only. No shell, inherited DSN or arbitrary executable.
    return subprocess.run(argv, check=require_success, capture_output=True, text=True,
                          input=input_text, env=env, timeout=240, cwd=INTEGRATED)


def pg_command(name, *args):
    if name not in ('initdb','pg_ctl','postgres','createdb','psql'):
        raise ValueError('Unapproved PostgreSQL executable')
    return [str(PG_BIN/name), *map(str,args)]


def execute_tests(env, modules, expected):
    # Worker processes spawned by race fixtures need this separate normal module
    # execution context, not an interactive stdin script.
    code = """import json, unittest
modules = %r
suite = unittest.defaultTestLoader.loadTestsFromNames(modules)
result = unittest.TextTestRunner(verbosity=2).run(suite)
summary = dict(tests=result.testsRun, failures=len(result.failures), errors=len(result.errors), skipped=len(result.skipped))
print(json.dumps(summary, sort_keys=True))
raise SystemExit(0 if result.wasSuccessful() and not result.skipped and result.testsRun == %d else 1)
""" % (modules, expected)
    return command([sys.executable, '-c', code],env,require_success=False)


def main():
    env = dict(os.environ)
    lab = validate_environment(env, uid=os.geteuid(), temp_path=Path(env.get('RUNNER_TEMP','')).resolve())
    offline_env = dict(env, PYTHONPATH=str(INTEGRATED/'tests')+os.pathsep+str(INTEGRATED))
    offline = execute_tests(offline_env, OFFLINE_MODULES, 329)
    print(offline.stdout)
    print(offline.stderr, file=sys.stderr)
    if offline.returncode != 0:
        raise RuntimeError('Offline baseline failed or skipped tests')
    for name in ('initdb','pg_ctl','postgres','createdb','psql'):
        if not (PG_BIN/name).is_file() or not os.access(PG_BIN/name,os.X_OK):
            raise RuntimeError('Preinstalled PostgreSQL 16 executables unavailable')
    version = command(pg_command('postgres','--version'),env).stdout.strip()
    if not re.fullmatch(r'postgres \(PostgreSQL\) 16\.[0-9]+(?: .*)?', version):
        raise RuntimeError('PostgreSQL 16 required')
    lab.mkdir(mode=0o700)
    (lab/'LOCAL_SYNTHETIC_ONLY').write_text(MARKER+'\n')
    (lab/'socket').mkdir(mode=0o700)
    (lab/'install').mkdir(mode=0o700)
    (lab/'install'/'bin').symlink_to(PG_BIN,target_is_directory=True)
    data = lab/'data'
    started = False
    try:
        command(pg_command('initdb','-D',data,'--auth-local=trust','--auth-host=reject',
                           '--encoding=UTF8','--no-locale'),env)
        with (data/'postgresql.conf').open('a') as f:
            f.write("\nlisten_addresses = ''\nport = 55439\n"+
                    "unix_socket_directories = '"+str(lab/'socket')+"'\n"+
                    "unix_socket_permissions = 0700\nmax_connections = 40\n"+
                    "log_statement = 'none'\nlog_min_error_statement = 'panic'\n")
        # If startup fails after spawning the server, finally still attempts stop.
        started = True
        command(pg_command('pg_ctl','-D',data,'-l',lab/'server.log','start','-w'),env)
        command(pg_command('createdb','-h',lab/'socket','-p','55439',DB),env)
        command(pg_command('psql','-X','-v','ON_ERROR_STOP=1','-h',lab/'socket','-p','55439','-d',DB),env,
                input_text='CREATE ROLE '+ROLE+' LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;\n')
        result = execute_tests(child_environment(env,lab), PG_MODULES, 12)
        # Only test names and sanitized counters; no server logs, DB or credentials.
        print(result.stdout)
        print(result.stderr,file=sys.stderr)
        if result.returncode != 0:
            raise RuntimeError("PostgreSQL suite failed or skipped tests")
    finally:
        if started:
            command(pg_command('pg_ctl','-D',data,'stop','-m','fast','-w'),env)
        # No recursive deletion: disposable hosted runner owns lifecycle. Data is
        # never uploaded; we do not risk deleting user paths on cleanup failures.


if __name__ == '__main__':
    try:
        main()
    except Exception:
        print('Isolated PostgreSQL validation failed; no live provider was configured',file=sys.stderr)
        raise SystemExit(1) from None
