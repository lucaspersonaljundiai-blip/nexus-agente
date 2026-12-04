"""One-shot, idempotent application of migrations/v8_multi_unrouted.sql by the worker (owner role).

Authorized by the owner (Lucas) in chat on 2026-12-03 as the only route that neither opens the database network
nor adds a service. Safety rails:
- runs only when NEXUS_V8_APPLY_MIGRATION == 'v8_multi_unrouted' AND the process is the private worker;
- executes only the reviewed file: its SHA-256 is pinned here, any other content is refused;
- additive only (two new tables + an INSERT-only grant to the receiver); IF NOT EXISTS makes a rerun a no-op;
- verifies the final grants and logs fixed codes only (never SQL text, DSNs or exception text).
Remove the environment variable after the first success: leaving it set is idempotent but reapplies the grant and opens an
owner connection on every boot.
"""
import hashlib
from pathlib import Path

import re

MIGRATION = Path(__file__).resolve().parents[1] / 'migrations' / 'v8_multi_unrouted.sql'
MIGRATION_SHA256 = '9279b6be2ffd2c971f026ea54acf004b448cfbf3926159da452a176fde7dfc75'
FLAG = 'NEXUS_V8_APPLY_MIGRATION'
FLAG_VALUE = 'v8_multi_unrouted'
INBOX, DONE = 'nexus_v7_test.v8_multi_unrouted_inbox', 'nexus_v7_test.v8_multi_unrouted_done'


def error_code(error):
    code = getattr(error, 'sqlstate', None)
    code = code if isinstance(code, str) and re.fullmatch(r'[0-9A-Z]{5}', code) else 'NONE'
    name = type(error).__name__
    return (name if re.fullmatch(r'[A-Za-z0-9_]{1,40}', name) else 'Error') + '_' + code


def _statements(raw):
    text = raw.decode('utf-8')
    lines = [l for l in text.splitlines() if l.strip() not in ('BEGIN;', 'COMMIT;')]
    return '\n'.join(lines)


def apply(connect, *, path=MIGRATION, log=print):
    """Apply and verify. Returns a fixed status string; raises nothing (a failure is a status)."""
    try:
        raw = Path(path).read_bytes()
        if hashlib.sha256(raw).hexdigest() != MIGRATION_SHA256:
            log('V8_MIGRATION_REFUSED_CONTENT'); return 'REFUSED_CONTENT'
        conn = connect()
        try:
            with conn.cursor() as cur:
                cur.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,0))', ('v8-apply-multi-unrouted',))
                cur.execute(_statements(raw))
                # reproduce, inside the same transaction and before COMMIT, the exact check the receiver runs at
                # connect time (v6_google_write_connection), for the receiver role: if the gate would refuse the
                # resulting ACL, the receiver would go dark, so we roll back instead of committing
                cur.execute("SELECT c.relname, p.name FROM pg_class c "
                            "CROSS JOIN unnest(ARRAY['SELECT','INSERT','UPDATE','DELETE','TRUNCATE',"
                            "'REFERENCES','TRIGGER']) AS p(name) "
                            "WHERE c.relnamespace='nexus_v7_test'::regnamespace "
                            "AND c.relkind IN ('r','p','v','m','f') "
                            "AND has_table_privilege('nexus_v6_runtime',c.oid,p.name)")
                granted = cur.fetchall()
                cur.execute("SELECT count(*) FROM information_schema.role_table_grants "
                            "WHERE table_schema='nexus_v7_test' AND table_name IN ('v8_multi_unrouted_inbox','v8_multi_unrouted_done') "
                            "AND grantee NOT IN (current_user,'nexus_v6_runtime') ")
                other_grantees = cur.fetchone()[0]
            from nexus_integrado.nexus_adaptacao.v6_google_write_connection import v7_runtime_grants_allowed
            if (not v7_runtime_grants_allowed(granted) or ('v8_multi_unrouted_inbox', 'INSERT') not in set(granted)
                    or other_grantees != 0):
                conn.rollback(); log('V8_MIGRATION_GRANTS_UNEXPECTED'); return 'GRANTS_UNEXPECTED'
            conn.commit()
        finally:
            conn.close()
        log('V8_MIGRATION_APPLIED_V8_MULTI_UNROUTED'); return 'APPLIED'
    except Exception as error:
        log('V8_MIGRATION_FAILED_' + error_code(error)); return 'FAILED'


def maybe_apply(env, *, log=print):
    from .v6_private_pilot_runtime import WORKER, owner_connection
    if env.get(FLAG) != FLAG_VALUE or env.get('RENDER_SERVICE_ID') != WORKER:
        return 'SKIPPED'
    return apply(lambda: owner_connection(env), log=log)
