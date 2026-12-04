"""One-shot, idempotent application of migrations/v8_multi_unrouted.sql by the worker (owner role).

Authorized by the owner (Lucas) in chat on 2026-12-03 as the only route that neither opens the database network
nor adds a service. Safety rails:
- runs only when NEXUS_V8_APPLY_MIGRATION == 'v8_multi_unrouted' AND the process is the private worker;
- executes only the reviewed file: its SHA-256 is pinned here, any other content is refused;
- additive only (two new tables + an INSERT-only grant to the receiver); IF NOT EXISTS makes a rerun a no-op;
- verifies the final grants and logs fixed codes only (never SQL text, DSNs or exception text).
Remove the environment variable after the first success; leaving it set is harmless (idempotent).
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
                cur.execute(_statements(raw))
                cur.execute("SELECT has_table_privilege('nexus_v6_runtime', %s, 'INSERT'),"
                            " has_table_privilege('nexus_v6_runtime', %s, 'SELECT'),"
                            " has_table_privilege('nexus_v6_runtime', %s, 'INSERT'),"
                            " has_table_privilege('nexus_v6_runtime', %s, 'SELECT')", (INBOX, INBOX, DONE, DONE))
                insert_inbox, select_inbox, insert_done, select_done = cur.fetchone()
            if not (insert_inbox is True and select_inbox is False and insert_done is False and select_done is False):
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
