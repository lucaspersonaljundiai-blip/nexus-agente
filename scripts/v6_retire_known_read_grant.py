"""Prepared private maintenance, default OFF; never exposed through WSGI.

Preserves the exact old encrypted READ row and lock before removing them from
the active enrollment slot. Does not decrypt, revoke Google tokens, enroll,
refresh, touch WRITE credentials, close V5, or start a pilot. Requires separate
approval. A successful receipt means only that the slot was retired.

NEXUS_V6_RETIRE_KNOWN_READ=YES python -m scripts.v6_retire_known_read_grant
"""
from datetime import datetime, timedelta, timezone
import json
import os
from urllib.parse import parse_qs, urlsplit
from .v6_google_storage_metadata_probe import approved_dsn, DATABASE

TOKEN_AT = datetime.fromisoformat('2026-11-13T12:48:13.107041+00:00')
LOCK_AT = datetime.fromisoformat('2026-11-17T00:06:41.456247+00:00')
REFERENCE = 'v6-read-slot-20261117-000641'
TABLE = 'nexus_oauth_v1.retired_read_grant_20261117'


def eligible(row):
    """Metadata only: fixed binding counts, exact history, no in-flight intent."""
    if type(row) is not tuple or len(row) != 8:
        return False
    owner, tokens, locks, matches, token_at, lock_at, older, now = row
    return (owner is True and tokens == locks == matches == 1
            and token_at == TOKEN_AT and lock_at == LOCK_AT
            and older is True and type(now) is datetime
            and now.tzinfo is not None and now.utcoffset() is not None
            and now > LOCK_AT + timedelta(minutes=11))


def retire_once(connect, *, approved=False):
    if approved is not True:
        return 'DENIED_NOT_APPROVED'
    conn = None
    committing = False
    try:
        conn = connect()
        if getattr(conn, 'autocommit', None) is not False:
            raise PermissionError()
        with conn.cursor() as cur:
            cur.execute('SELECT current_database()=%s,current_user=%s',
                        (DATABASE, 'nexus_inbox_teste'))
            if cur.fetchone() != (True, True):
                raise PermissionError()
            cur.execute('LOCK TABLE nexus_oauth_v1.tokens, nexus_oauth_v1.enrollment_locks IN SHARE ROW EXCLUSIVE MODE')
            cur.execute("""SELECT current_user='nexus_inbox_teste',
                (SELECT count(*) FROM nexus_oauth_v1.tokens),
                (SELECT count(*) FROM nexus_oauth_v1.enrollment_locks),
                count(*),min(t.created_at),max(l.created_at),
                bool_and(age(t.xmin)>age(l.xmin)),clock_timestamp()
                FROM nexus_oauth_v1.tokens t
                JOIN nexus_oauth_v1.enrollment_locks l USING(binding_hash)""")
            if not eligible(cur.fetchone()):
                raise PermissionError()
            cur.execute('SELECT to_regclass(%s) IS NULL', (TABLE,))
            if cur.fetchone() != (True,):
                # Never retry a prior/uncertain retirement or trust an existing
                # arbitrary archive table. Private readback must decide next.
                raise PermissionError()
            cur.execute("""CREATE TABLE nexus_oauth_v1.retired_read_grant_20261117 (
                operation_ref TEXT PRIMARY KEY,
                binding_hash BYTEA NOT NULL,
                key_id TEXT NOT NULL, nonce BYTEA NOT NULL,
                ciphertext BYTEA NOT NULL, token_created_at TIMESTAMPTZ NOT NULL,
                lock_owner_hash BYTEA NOT NULL, lock_created_at TIMESTAMPTZ NOT NULL,
                archived_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp())""")
            cur.execute('REVOKE ALL ON nexus_oauth_v1.retired_read_grant_20261117 FROM PUBLIC, nexus_pilot_runtime_v1, nexus_v6_runtime')
            cur.execute("""SELECT NOT EXISTS (
                SELECT 1 FROM pg_class c CROSS JOIN LATERAL
                aclexplode(coalesce(c.relacl,acldefault('r',c.relowner))) a
                WHERE c.oid='nexus_oauth_v1.retired_read_grant_20261117'::regclass
                AND a.grantee<>c.relowner)""")
            if cur.fetchone() != (True,):
                raise PermissionError()
            cur.execute("""INSERT INTO nexus_oauth_v1.retired_read_grant_20261117
                (operation_ref,binding_hash,key_id,nonce,ciphertext,
                 token_created_at,lock_owner_hash,lock_created_at)
                SELECT %s,t.binding_hash,t.key_id,t.nonce,t.ciphertext,
                       t.created_at,l.owner_hash,l.created_at
                FROM nexus_oauth_v1.tokens t
                JOIN nexus_oauth_v1.enrollment_locks l USING(binding_hash)
                WHERE t.created_at=%s AND l.created_at=%s
                  AND age(t.xmin)>age(l.xmin)""", (REFERENCE, TOKEN_AT, LOCK_AT))
            if cur.rowcount != 1:
                raise PermissionError()
            cur.execute("""SELECT count(*) FROM nexus_oauth_v1.retired_read_grant_20261117 a
                JOIN nexus_oauth_v1.tokens t USING(binding_hash)
                JOIN nexus_oauth_v1.enrollment_locks l USING(binding_hash)
                WHERE a.operation_ref=%s AND a.key_id=t.key_id AND a.nonce=t.nonce
                  AND a.ciphertext=t.ciphertext AND a.token_created_at=t.created_at
                  AND a.lock_owner_hash=l.owner_hash AND a.lock_created_at=l.created_at""", (REFERENCE,))
            if cur.fetchone() != (1,):
                raise PermissionError()
            cur.execute("""DELETE FROM nexus_oauth_v1.tokens t USING
                nexus_oauth_v1.retired_read_grant_20261117 a
                WHERE a.operation_ref=%s AND t.binding_hash=a.binding_hash
                  AND t.created_at=a.token_created_at AND t.key_id=a.key_id
                  AND t.nonce=a.nonce AND t.ciphertext=a.ciphertext""", (REFERENCE,))
            if cur.rowcount != 1:
                raise PermissionError()
            cur.execute("""DELETE FROM nexus_oauth_v1.enrollment_locks l USING
                nexus_oauth_v1.retired_read_grant_20261117 a
                WHERE a.operation_ref=%s AND l.binding_hash=a.binding_hash
                  AND l.owner_hash=a.lock_owner_hash AND l.created_at=a.lock_created_at""", (REFERENCE,))
            if cur.rowcount != 1:
                raise PermissionError()
        committing = True
        conn.commit()
        return 'KNOWN_READ_SLOT_RETIRED_NOT_CONNECTED'
    except Exception:
        if conn is not None:
            try:
                conn.rollback()
            except Exception:
                pass
        return ('RETIREMENT_UNKNOWN_NO_RETRY' if committing
                else 'RETIREMENT_DENIED_OR_ROLLED_BACK')
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def main():
    env = os.environ
    if (env.get('NEXUS_V6_RETIRE_KNOWN_READ') != 'YES'
            or not approved_dsn(env.get('NEXUS_CATALOG_DATABASE_URL'))):
        result = 'DENIED_NOT_APPROVED'
    else:
        import psycopg
        dsn = env['NEXUS_CATALOG_DATABASE_URL']
        tls = parse_qs(urlsplit(dsn).query).get('sslmode', ['require'])[0]
        def connect():
            return psycopg.connect(dsn, autocommit=False, connect_timeout=5,
                sslmode=tls, require_auth='scram-sha-256',
                options='-c statement_timeout=5000 -c lock_timeout=2000')
        result = retire_once(connect, approved=True)
    print(json.dumps({'status': result}))
    return 0 if result == 'KNOWN_READ_SLOT_RETIRED_NOT_CONNECTED' else 2


if __name__ == '__main__':
    raise SystemExit(main())
