"""Private LAB READ-policy activation. Inspection by default; never auto-retry.

Requires an operator-provided private administrative process, not the web role.
Does not discover credentials, provision consent, grant privileges or call Google.
"""
import argparse
import ctypes
from datetime import datetime
import getpass
import json
import os
from pathlib import Path
import resource
import signal
import sys
import warnings

DB = 'nexus_whatsapp_test_inbox'
HOST = 'dpg-dbcp0h7avr4c73ctspb0-a'
RUNTIME = 'nexus_pilot_runtime_v1'
TABLE = 'nexus_calendar_policy_v1.policies'
LIVE = '1ead430c48ad42d155bc3d1e9cb04b88441e7af3'
SHELL_LOGIN = 'nexuswhatsapptestinbox_46vz_user'
SHELL_OWNER = 'nexus_whatsapp_test_inbox_user'
KEYS = ('operator_id', 'clinic_id', 'calendar_id', 'google_account')
PAYLOAD_KEYS = set(KEYS) | {'professional_id', 'unit_id', 'calendar_timezone'}
SELECT = ("SELECT revision,CASE WHEN isfinite(valid_until) THEN valid_until ELSE NULL END,"
          "valid_until = 'infinity'::timestamptz,read_authorized,clinic_consented,paused,revoked,"
          "key_id,nonce,ciphertext,clock_timestamp() FROM " + TABLE + " WHERE binding_hash=%s")
CUSTODY = """SELECT current_database()=%s, session_user=current_user,
 current_user<>%s, c.relowner=(SELECT oid FROM pg_catalog.pg_roles WHERE rolname=current_user),
 (SELECT ssl FROM pg_catalog.pg_stat_ssl WHERE pid=pg_backend_pid()),
 has_table_privilege(%s,c.oid,'INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER'),
 has_any_column_privilege(%s,c.oid,'INSERT,UPDATE,REFERENCES'),
 pg_has_role(%s,c.relowner,'MEMBER')
 FROM pg_catalog.pg_class c WHERE c.oid='nexus_calendar_policy_v1.policies'::regclass"""
RENDER_CUSTODY = """SELECT current_database()=%s,
 session_user=%s AND current_user=%s AND
 (session_user=current_user OR
 (pg_has_role(session_user,current_user,'MEMBER') AND
  pg_has_role(session_user,current_user,'SET'))),
 current_user<>%s AND session_user<>%s,
 c.relowner=(SELECT oid FROM pg_catalog.pg_roles WHERE rolname=current_user),
 (SELECT ssl FROM pg_catalog.pg_stat_ssl WHERE pid=pg_backend_pid()),
 has_table_privilege(%s,c.oid,'INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER'),
 has_any_column_privilege(%s,c.oid,'INSERT,UPDATE,REFERENCES'),
 pg_has_role(%s,c.relowner,'MEMBER')
 FROM pg_catalog.pg_class c WHERE c.oid='nexus_calendar_policy_v1.policies'::regclass"""
UPDATE = ("UPDATE " + TABLE + " SET valid_until='infinity'::timestamptz "
          "WHERE binding_hash=%s AND revision=%s AND valid_until=%s "
          "AND read_authorized IS TRUE AND clinic_consented IS TRUE "
          "AND paused IS FALSE AND revoked IS FALSE "
          "AND key_id=%s AND nonce=%s AND ciphertext=%s RETURNING revision")


def require(condition):
    if not condition: raise ValueError('private_guard_failed')


def custody(cur, render_shell=False):
    if render_shell:
        cur.execute(RENDER_CUSTODY, (DB, SHELL_LOGIN, SHELL_OWNER,
                    RUNTIME, RUNTIME, RUNTIME, RUNTIME, RUNTIME))
    else:
        cur.execute(CUSTODY, (DB, RUNTIME, RUNTIME, RUNTIME, RUNTIME))
    require(cur.fetchone() == (True, True, True, True, True, False, False, False))


def validate(row, cipher, locator, binding):
    from zoneinfo import ZoneInfo
    from nexus_adaptacao.google_oauth_pg_storage import _unique_object
    require(row is not None and len(row) == 11)
    revision, expiry, continuous, authorized, consented, paused, revoked = row[:7]
    require(type(revision) is int and 0 < revision < 9223372036854775807)
    require(all(type(v) is bool for v in row[2:7]))
    require((authorized, consented, paused, revoked) == (True, True, False, False))
    require(type(row[10]) is datetime and row[10].tzinfo is not None
            and row[10].utcoffset() is not None)
    if continuous:
        require(expiry is None)
    else:
        require(type(expiry) is datetime and expiry.tzinfo is not None
                and expiry.utcoffset() is not None and expiry <= row[10])
    raw = cipher.open('calendar-read-policy', locator, row[7:10])
    require(type(raw) is bytes and len(raw) <= 16384)
    data = json.loads(raw, object_pairs_hook=_unique_object)
    require(type(data) is dict and set(data) == PAYLOAD_KEYS)
    require(all(type(v) is str and 1 <= len(v) <= 512
                and all(ord(c) >= 33 and ord(c) != 127 for c in v) for v in data.values()))
    require(all(data[k] == binding[k] for k in KEYS))
    ZoneInfo(data['calendar_timezone'])


def activate(conn, *, cipher, index_key, binding, execute=False, render_shell=False):
    """Caller supplies a fresh owned connection; only fixed statuses leave here."""
    # Never roll back a caller's existing transaction or accept autocommit.
    if (conn.autocommit is not False
            or getattr(conn.info.transaction_status, 'name', None) != 'IDLE'):
        return 'BLOCKED: fresh_transaction_required'
    committing = False
    try:
        require(type(execute) is bool and type(render_shell) is bool
                and type(binding) is dict and set(binding) == set(KEYS))
        require(type(index_key) is bytes and len(index_key) == 32)
        require(all(type(binding[k]) is str and 1 <= len(binding[k]) <= 512
                    and all(ord(c) >= 33 and ord(c) != 127 for c in binding[k]) for k in KEYS))
        from nexus_adaptacao.google_oauth_pg_storage import _digest
        locator = _digest(index_key, 'calendar-read-policy-binding', [binding[k] for k in KEYS])
        with conn.cursor() as cur:
            cur.execute('SET TRANSACTION READ WRITE' if execute else 'SET TRANSACTION READ ONLY')
            custody(cur, render_shell)
            cur.execute(SELECT + (' FOR UPDATE' if execute else ''), (locator,))
            before = cur.fetchone()
            validate(before, cipher, locator, binding)
            if not execute:
                conn.rollback()
                return 'INSPECTED_CONTINUOUS' if before[2] else 'INSPECTED_EXPIRED_READY_FOR_REVIEW'
            if before[2]:
                conn.rollback()
                return 'ALREADY_CONTINUOUS_NO_CHANGE'
            cur.execute(UPDATE, (locator, before[0], before[1], *before[7:10]))
            changed = cur.fetchone()
            require(changed is not None and len(changed) == 1 and type(changed[0]) is int
                    and changed[0] > before[0] and cur.fetchone() is None)
            cur.execute(SELECT, (locator,))
            after = cur.fetchone()
            validate(after, cipher, locator, binding)
            require(after[0] == changed[0] and after[1] is None and after[2] is True
                    and after[3:10] == before[3:10])
            custody(cur, render_shell)
        committing = True
        conn.commit()
        return 'COMMITTED_CONTINUOUS_READ_ONLY'
    except Exception:
        if committing: return 'COMMIT_UNCERTAIN_DO_NOT_RETRY'
        try: conn.rollback()
        except Exception: return 'ROLLBACK_UNCERTAIN_DO_NOT_RETRY'
        return 'BLOCKED: activation_rejected_no_commit'


def shell_password():
    """No fallback to echoed input; no core dump or same-UID ptrace while live."""
    require(os.environ.get('RENDER_GIT_COMMIT') == LIVE)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    libc = ctypes.CDLL(None, use_errno=True)
    require(libc.prctl(4, 0, 0, 0, 0) == 0)  # Linux PR_SET_DUMPABLE=0
    require(libc.prctl(3, 0, 0, 0, 0) == 0)  # PR_GET_DUMPABLE
    require(resource.getrlimit(resource.RLIMIT_CORE) == (0, 0))
    def expired(signum, frame):
        raise TimeoutError('private_maintenance_deadline')
    signal.signal(signal.SIGALRM, expired)
    signal.alarm(180)
    with warnings.catch_warnings():
        warnings.simplefilter('error', getpass.GetPassWarning)
        password = getpass.getpass('ADMIN_PASSWORD_NO_ECHO: ')
    require(bool(password) and '\n' not in password and '\r' not in password)
    return password


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--execute-approved-until-revoked', action='store_true')
    parser.add_argument('--render-shell-password', action='store_true',
                        help='Reviewed existing-LAB Shell exception; password only via hidden terminal input')
    args = parser.parse_args()
    conn = None
    password = None
    try:
        # Explicit private custody only. Never fall back to application DSNs.
        import psycopg
        from psycopg.conninfo import conninfo_to_dict
        if args.render_shell_password:
            require(os.environ.get('RENDER_GIT_COMMIT') == LIVE)
            dsn = 'postgresql://' + SHELL_LOGIN + '@' + HOST + '/' + DB
        else:
            dsn = os.environ['NEXUS_GOOGLE_POLICY_ADMIN_DSN']
            info = conninfo_to_dict(dsn)
            require(info.get('host') == HOST and info.get('dbname') == DB
                    and info.get('port', '5432') == '5432'
                    and bool(info.get('user')) and info['user'] != RUNTIME)
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'nexus_integrado'))
        from nexus_adaptacao.google_integration_runtime import build_storage_dependencies
        from nexus_adaptacao.google_oauth_pg_storage import _unique_object
        rows = json.loads(os.environ['NEXUS_GOOGLE_BINDINGS_JSON'], object_pairs_hook=_unique_object)
        require(type(rows) is list and len(rows) == 1 and type(rows[0]) is list and len(rows[0]) == 4)
        deps = build_storage_dependencies(os.environ, dsn=dsn)
        kwargs = {}
        if args.render_shell_password:
            password = shell_password()
            kwargs['password'] = password
        conn = psycopg.connect(dsn, **kwargs, sslmode='require', connect_timeout=5, autocommit=False,
            options='-c search_path=pg_catalog,public -c statement_timeout=5000 '
                    '-c lock_timeout=2000 -c idle_in_transaction_session_timeout=15000 '
                    '-c default_transaction_read_only=on')
        status = activate(conn, cipher=deps.cipher, index_key=deps.index_key,
                          binding=dict(zip(KEYS, rows[0])), execute=args.execute_approved_until_revoked,
                          render_shell=args.render_shell_password)
    except Exception:
        status = 'BLOCKED: private_admin_context_unavailable'
    finally:
        signal.alarm(0)
        password = None
        if 'kwargs' in locals(): kwargs.clear()
        if conn is not None:
            try: conn.close()
            except Exception: pass
    print(status)
    return 0 if status.startswith(('INSPECTED_', 'ALREADY_', 'COMMITTED_')) else 1


if __name__ == '__main__': raise SystemExit(main())
