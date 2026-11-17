"""Private TEST-only metadata probe; no token values or reconciliation.

NEXUS_V6_GOOGLE_STORAGE_READONLY=YES python -m scripts.v6_google_storage_metadata_probe
Uses only an existing private DSN, forces a READ ONLY transaction, and rolls
back. No OAuth, unlock, credential mutation, DDL, Calendar or Meta requests.
"""
import json
import os
import sys
from urllib.parse import urlsplit, unquote, parse_qs

HOST = 'dpg-dbqggalbedkc73dhkn30-a'
DATABASE = 'nexus_whatsapp_inbox_teste'


def approved_dsn(dsn):
    try:
        if (type(dsn) is not str or not 1 <= len(dsn) <= 8192
                or any(ord(c) < 33 or ord(c) == 127 for c in dsn)):
            return False
        p = urlsplit(dsn)
        q = parse_qs(p.query, strict_parsing=True)
        return (p.scheme in ('postgres', 'postgresql')
                and p.hostname in (HOST, HOST + '.internal')
                and p.port in (None, 5432)
                and bool(p.username and p.password)
                and unquote(p.path) == '/' + DATABASE and not p.fragment
                and set(q) <= {'sslmode', 'require_auth'}
                and q.get('sslmode', ['require']) in (
                    ['require'], ['verify-ca'], ['verify-full'])
                and q.get('require_auth', ['scram-sha-256']) == ['scram-sha-256'])
    except (ValueError, TypeError):
        return False


def run(*, environ=None, connect=None, output=None):
    env = os.environ if environ is None else environ
    out = sys.stdout if output is None else output
    report = {'status': 'DISABLED', 'binding_verified': False,
              'transaction_readonly': False, 'schema_present': False,
              'token_rows': None, 'enrollment_lock_rows': None}
    dsn = env.get('NEXUS_CATALOG_DATABASE_URL')
    if (env.get('NEXUS_V6_GOOGLE_STORAGE_READONLY') != 'YES'
            or not approved_dsn(dsn)):
        out.write(json.dumps(report, sort_keys=True) + '\n')
        return 2
    conn = None
    try:
        if connect is None:
            import psycopg
            connect = psycopg.connect
        tls = parse_qs(urlsplit(dsn).query).get('sslmode', ['require'])[0]
        conn = connect(dsn, autocommit=False, connect_timeout=5,
                       sslmode=tls, require_auth='scram-sha-256',
                       options='-c default_transaction_read_only=on -c statement_timeout=5000 -c lock_timeout=2000')
        with conn.cursor() as cur:
            cur.execute("SELECT current_database()=%s, current_setting('transaction_read_only')='on'", (DATABASE,))
            bound, readonly = cur.fetchone()
            report['binding_verified'] = bound is True
            report['transaction_readonly'] = readonly is True
            if bound is not True or readonly is not True:
                raise PermissionError()
            cur.execute("SELECT EXISTS (SELECT 1 FROM pg_namespace WHERE nspname='nexus_oauth_v1')")
            report['schema_present'] = cur.fetchone()[0] is True
            if report['schema_present']:
                cur.execute('SELECT count(*) FROM nexus_oauth_v1.tokens')
                report['token_rows'] = cur.fetchone()[0]
                cur.execute('SELECT count(*) FROM nexus_oauth_v1.enrollment_locks')
                report['enrollment_lock_rows'] = cur.fetchone()[0]
            report['status'] = 'METADATA_READ_ONLY_NOT_RECONCILED'
    except Exception:
        # No exception body, DSN, token/key/identity or row contents in logs.
        report['status'] = 'METADATA_UNAVAILABLE_NOT_RECONCILED'
    finally:
        if conn is not None:
            try:
                conn.rollback()
            except Exception:
                report['status'] = 'METADATA_UNAVAILABLE_NOT_RECONCILED'
            try:
                conn.close()
            except Exception:
                report['status'] = 'METADATA_UNAVAILABLE_NOT_RECONCILED'
    out.write(json.dumps(report, sort_keys=True) + '\n')
    return 0 if report['status'] == 'METADATA_READ_ONLY_NOT_RECONCILED' else 2


if __name__ == '__main__':
    raise SystemExit(run())
