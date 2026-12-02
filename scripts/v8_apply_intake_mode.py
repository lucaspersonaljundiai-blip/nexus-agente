"""Review/apply the pinned V8 mode migration; PLAN is the read-only default.

Uses the existing private owner DSN only. No bootstrap, send, credential change,
schema repair, automatic retry or flag activation. --disposable changes only
the database to the already authorized v7_disposable test database.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
from urllib.parse import parse_qs, unquote, urlsplit

from .v6_google_storage_metadata_probe import approved_dsn


DATABASE = 'nexus_whatsapp_inbox_teste'
OWNER = 'nexus_inbox_teste'
SQL_SHA256 = '14ea2d6389adbe4ed9d01777635e50a56f9770ad8bb73d6360ebb5df7fc97e72'
ROOT = Path(__file__).resolve().parents[1]
TABLES = (
    'v8_intake_events', 'v8_intake_inbox', 'v8_intake_outbox', 'v8_intake_states',
    'v8_session_booking_claims', 'v8_session_epochs', 'v8_session_events',
    'v8_session_inbox', 'v8_session_outbox', 'v8_session_sessions',
)
NEW_TABLES = ('v8_intake_audio_outbox', 'v8_intake_voice')
PROTECTED = {'v8s-solo-20261119-a': 'BOOKED', 'v8s-solo-20261120-b': 'NEEDS_REOFFER'}
# The 20/11 offer was never selected; at its deadline the worker persisted the
# terminal EXPIRED phase (read-only check, 01/12/2026: EXPIRED, generation 1,
# revision 3). Only that one forward transition is accepted. The BOOKED
# session stays exact, and any other phase still blocks before DDL.
PROTECTED_ALLOWED = {
    'v8s-solo-20261119-a': frozenset({'BOOKED'}),
    'v8s-solo-20261120-b': frozenset({'NEEDS_REOFFER', 'EXPIRED'}),
}
STAGES = ('WAIT_USER', 'MOTIVE', 'REVIEW_MOTIVE', 'VISIT', 'REVIEW_VISIT',
          'EXAMS', 'REVIEW_EXAMS', 'EXAM_KIND', 'REVIEW_EXAM_KIND',
          'FINAL_REVIEW', 'COMPLETE')
FUNCTION_HASHES = {
    'v8_session_immutable_history': '285045cc0d6c52b4e24eee34392bf303c96cebb618247c9aa6bd49634d52a386',
    'v8_session_immutable_identity': '6473ade668538c332b826a5f172540a28b7b184dc1f9c2b09518ff6389482cbc',
    'v8_intake_immutable_history': 'd5660b6605c83a4e3064f5ac610142190f89b37058bf52b535622a477d386578',
    'v8_intake_immutable_identity': '5ef2fbf2dae7f2a61ff8eae44ab6579082af81ca544973b1d424bcf20ce6b923',
    'v8_intake_outbox_once': '890d3063b3d1a463b9d2e921de255ea69d564e6a3b59159f115d935f3cafbf12',
    'v8_session_fresh_origin_guard': '12b3a11393e4a6aa49f403f4c4a81a3050b6df13277368cc936bc1a74c821583',
}
MODE_FUNCTION_HASHES = {
    'v8_intake_format_identity_guard': 'de21ac67db676b91baa8a7aedbc0f9d6af357474f865d4d63f7f899ef1b4ee8e',
    'v8_intake_audio_once': 'b11a76a448e26cf07efeb9797aa673568e482bf2bf4e0cc1c31cefa9941f4bac',
    'v8_session_fresh_origin_guard': '293a22e9586e4c0c3644729c455a7cf3f00c7c70968c67e83ceaec39a66a1145',
}
# tgtype: ROW=1, BEFORE=2, INSERT=4, DELETE=8, UPDATE=16.
TRIGGERS = {
    ('v8_intake_states', 'v8_intake_identity_immutable'): ('v8_intake_immutable_identity', 27),
    ('v8_intake_inbox', 'v8_intake_inbox_immutable'): ('v8_intake_immutable_history', 27),
    ('v8_intake_events', 'v8_intake_events_immutable'): ('v8_intake_immutable_history', 27),
    ('v8_intake_outbox', 'v8_intake_outbox_once'): ('v8_intake_outbox_once', 27),
    ('v8_session_sessions', 'v8_session_identity_immutable'): ('v8_session_immutable_identity', 19),
    ('v8_session_sessions', 'v8_session_fresh_origin_guard'): ('v8_session_fresh_origin_guard', 23),
    ('v8_session_inbox', 'v8_session_inbox_immutable'): ('v8_session_immutable_history', 27),
    ('v8_session_events', 'v8_session_events_immutable'): ('v8_session_immutable_history', 27),
}
MODE_TRIGGERS = {
    ('v8_intake_states', 'v8_intake_format_identity_guard'): ('v8_intake_format_identity_guard', 23),
    ('v8_intake_voice', 'v8_intake_voice_immutable'): ('v8_intake_immutable_history', 27),
    ('v8_intake_audio_outbox', 'v8_intake_audio_once'): ('v8_intake_audio_once', 27),
}


class Denied(Exception):
    """Only static reason codes may be exported; never database exceptions."""


def require(condition, reason):
    if not condition:
        raise Denied(reason)


def migration_body(root=ROOT):
    source = (Path(root) / 'migrations' / 'v8_intake_mode.sql').read_bytes()
    require(hashlib.sha256(source).hexdigest() == SQL_SHA256, 'SQL_HASH_MISMATCH')
    text = source.decode('utf-8')
    boundaries = list(re.finditer(r'(?m)^(BEGIN|COMMIT);$', text))
    require(len(boundaries) == 2 and [m.group(1) for m in boundaries] == ['BEGIN', 'COMMIT'],
            'SQL_TRANSACTION_WRAPPER_INVALID')
    first, last = boundaries
    require(all(not line.strip() or line.lstrip().startswith('--')
                for line in text[:first.start()].splitlines())
            and not text[last.end():].strip(), 'SQL_TRANSACTION_WRAPPER_INVALID')
    return text[first.end():last.start()]


def _flat(value):
    """Normalize catalog rendering, retaining every non-formatting token."""
    return re.sub(r'\s|[()]', '', value).replace('::text', '')


def _boolean_check(value):
    """Parse only catalog CHECK boolean grouping; never evaluate SQL.

    Redundant parentheses and associative AND/OR grouping are harmless, but
    moving an AND across an OR must not pass the preflight comparison.
    """
    value = value.replace('::text', '')
    tokens = re.findall(r"'(?:[^']|'')*'|[A-Za-z_][A-Za-z_0-9]*|[()=]", value)
    require(''.join(tokens) == re.sub(r'\s', '', value)
            and tokens and tokens.pop(0) == 'CHECK', 'FRESH_ORIGIN_CHECK_MISMATCH')
    position = 0

    def join(operator, left, right):
        return (operator,) + (left[1:] if left[0] == operator else (left,)) + (
            right[1:] if right[0] == operator else (right,))

    def factor():
        nonlocal position
        require(position < len(tokens), 'FRESH_ORIGIN_CHECK_MISMATCH')
        if tokens[position] == '(':
            position += 1
            node = expression()
            require(position < len(tokens) and tokens[position] == ')', 'FRESH_ORIGIN_CHECK_MISMATCH')
            position += 1
            return node
        start = position
        while position < len(tokens) and tokens[position] not in ('(', ')', 'AND', 'OR'):
            position += 1
        require(position > start, 'FRESH_ORIGIN_CHECK_MISMATCH')
        return ('ATOM',) + tuple(tokens[start:position])

    def conjunction():
        nonlocal position
        node = factor()
        while position < len(tokens) and tokens[position] == 'AND':
            position += 1
            node = join('AND', node, factor())
        return node

    def expression():
        nonlocal position
        node = conjunction()
        while position < len(tokens) and tokens[position] == 'OR':
            position += 1
            node = join('OR', node, conjunction())
        return node

    parsed = expression()
    require(position == len(tokens), 'FRESH_ORIGIN_CHECK_MISMATCH')
    return parsed


def _origin_check():
    fields = ('source_run_id', 'carried_run_id', 'source_revision',
              'source_state_sha256', 'carried_state_sha256')
    legacy = "origin_kind='LEGACY_ADOPTION' AND fresh_intake_id IS NULL AND " + ' AND '.join(
        name + ' IS NOT NULL' for name in fields)
    fresh = "origin_kind='FRESH_INTAKE' AND fresh_intake_id IS NOT NULL AND " + ' AND '.join(
        name + ' IS NULL' for name in fields)
    return _boolean_check('CHECK ((' + legacy + ') OR (' + fresh + '))')


def _legacy_stage_check(value):
    values = ','.join("'" + stage + "'" for stage in STAGES)
    return _flat(value) in {
        _flat("CHECK (state_json->>'stage' IN (" + values + '))'),
        _flat("CHECK ((state_json->>'stage') = ANY (ARRAY[" + values + ']))'),
    }


def _schema(cur, *, after=False):
    cur.execute("/* v8-mode:tables */ SELECT c.relname,c.relkind,pg_get_userbyid(c.relowner),"
                "pg_get_userbyid(n.nspowner) FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace "
                "WHERE n.nspname='nexus_v7_test' AND c.relname=ANY(%s)", (list(TABLES + NEW_TABLES),))
    tables = {name: (kind, owner, schema_owner) for name, kind, owner, schema_owner in cur.fetchall()}
    require(set(tables) == set(TABLES + (NEW_TABLES if after else ())),
            'MODE_SCHEMA_PRESENT_OR_BASE_TABLES_MISSING')
    require(all(value == ('r', OWNER, OWNER) for value in tables.values()), 'TABLE_OWNER_OR_KIND_MISMATCH')

    cur.execute("/* v8-mode:columns */ SELECT c.relname,a.attname,format_type(a.atttypid,a.atttypmod),"
                "a.attnotnull,pg_get_expr(d.adbin,d.adrelid) FROM pg_attribute a "
                "JOIN pg_class c ON c.oid=a.attrelid JOIN pg_namespace n ON n.oid=c.relnamespace "
                "LEFT JOIN pg_attrdef d ON d.adrelid=a.attrelid AND d.adnum=a.attnum "
                "WHERE n.nspname='nexus_v7_test' AND c.relname IN ('v8_intake_states','v8_session_sessions') "
                "AND a.attnum>0 AND NOT a.attisdropped")
    columns = {(table, name): (kind, notnull, default) for table, name, kind, notnull, default in cur.fetchall()}
    expected = {
        ('v8_session_sessions', 'origin_kind'): ('text', True),
        ('v8_session_sessions', 'fresh_intake_id'): ('text', False),
        ('v8_session_sessions', 'source_run_id'): ('text', False),
        ('v8_session_sessions', 'carried_run_id'): ('text', False),
        ('v8_session_sessions', 'source_revision'): ('integer', False),
        ('v8_session_sessions', 'source_state_sha256'): ('text', False),
        ('v8_session_sessions', 'carried_state_sha256'): ('text', False),
        ('v8_intake_states', 'state_json'): ('jsonb', True),
        ('v8_intake_states', 'revision'): ('bigint', True),
    }
    require(all(columns.get(key, ())[:2] == value for key, value in expected.items()), 'FRESH_ORIGIN_COLUMNS_MISSING')
    version = columns.get(('v8_intake_states', 'protocol_version'))
    require(version == ('smallint', True, '1') if after else version is None,
            'PROTOCOL_VERSION_COLUMN_UNEXPECTED')

    cur.execute("/* v8-mode:functions */ SELECT p.proname,p.prosecdef,p.proconfig,pg_get_userbyid(p.proowner),"
                "encode(sha256(convert_to(p.prosrc,'UTF8')),'hex') FROM pg_proc p "
                "JOIN pg_namespace n ON n.oid=p.pronamespace WHERE n.nspname='nexus_v7_test' "
                "AND p.pronargs=0 AND p.proname=ANY(%s)",
                (list(set(FUNCTION_HASHES) | set(MODE_FUNCTION_HASHES)),))
    functions = {name: (security, config, owner, digest)
                 for name, security, config, owner, digest in cur.fetchall()}
    wanted = dict(FUNCTION_HASHES, **(MODE_FUNCTION_HASHES if after else {}))
    require(set(functions) == set(wanted)
            and all(functions[name] == (False, None, OWNER, digest) for name, digest in wanted.items()),
            'MIGRATION_FUNCTION_IDENTITY_MISMATCH')

    cur.execute("/* v8-mode:triggers */ SELECT c.relname,t.tgname,p.proname,t.tgtype,t.tgenabled,"
                "t.tgqual IS NULL,t.tgnargs,n.nspname FROM pg_trigger t "
                "JOIN pg_class c ON c.oid=t.tgrelid JOIN pg_namespace cn ON cn.oid=c.relnamespace "
                "JOIN pg_proc p ON p.oid=t.tgfoid JOIN pg_namespace n ON n.oid=p.pronamespace "
                "WHERE cn.nspname='nexus_v7_test' AND c.relname=ANY(%s) AND NOT t.tgisinternal",
                (list(TABLES + (NEW_TABLES if after else ())),))
    triggers = {(table, name): (fn, kind, enabled, unqualified, nargs, schema)
                for table, name, fn, kind, enabled, unqualified, nargs, schema in cur.fetchall()}
    required = dict(TRIGGERS)
    if after:
        required.update(MODE_TRIGGERS)
    require(all(key in triggers and triggers[key][:2] == value
                and triggers[key][2] in ('O', 'A')
                and triggers[key][3:] == (True, 0, 'nexus_v7_test')
                for key, value in required.items()), 'BASE_TRIGGER_MISSING_OR_CHANGED')

    cur.execute("/* v8-mode:constraints */ SELECT c.relname,k.conname,k.contype,k.convalidated,"
                "pg_get_constraintdef(k.oid) FROM pg_constraint k JOIN pg_class c ON c.oid=k.conrelid "
                "JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='nexus_v7_test' "
                "AND c.relname IN ('v8_intake_states','v8_session_sessions')")
    constraints = list(cur.fetchall())
    named = {name: (kind, validated, definition) for table, name, kind, validated, definition in constraints
             if table == 'v8_session_sessions'}
    origin = named.get('v8_session_exact_origin', ())
    require(len(origin) == 3 and origin[:2] == ('c', True) and _boolean_check(origin[2]) == _origin_check(),
            'FRESH_ORIGIN_CHECK_MISMATCH')
    unique = named.get('v8_session_fresh_intake_unique', ())
    require(len(unique) == 3 and unique[:2] == ('u', True)
            and _flat(unique[2]) == 'UNIQUEfresh_intake_id', 'FRESH_ORIGIN_UNIQUE_MISSING')
    fk = named.get('v8_session_fresh_intake_fk', ())
    require(len(fk) == 3 and fk[:2] == ('f', True)
            and _flat(fk[2]) == 'FOREIGNKEYfresh_intake_idREFERENCESnexus_v7_test.v8_intake_statesintake_id',
            'FRESH_ORIGIN_FOREIGN_KEY_MISSING')
    stage = [(name, kind, valid, definition) for table, name, kind, valid, definition in constraints
             if table == 'v8_intake_states' and kind == 'c'
             and (name == 'v8_intake_versioned_stage'
                  or all(token in definition for token in ('state_json', 'stage', 'WAIT_USER', 'FINAL_REVIEW')))]
    require(len(stage) == 1 and stage[0][2] is True, 'STAGE_CHECK_AMBIGUOUS_OR_UNVALIDATED')
    require(stage[0][0] == 'v8_intake_versioned_stage' if after else _legacy_stage_check(stage[0][3]),
            'STAGE_CHECK_DEFINITION_UNEXPECTED')


def _legacy_rows(cur, *, after=False):
    version = 'protocol_version=1 AND ' if after else ''
    cur.execute("/* v8-mode:legacy */ SELECT count(*) FROM nexus_v7_test.v8_intake_states "
                "WHERE NOT ((" + version + "NOT (state_json ? 'protocol_version') "
                "AND NOT (state_json ? 'mode') AND state_json ? 'stage' "
                "AND state_json->>'stage'=ANY(%s)) IS TRUE)", (list(STAGES),))
    require(cur.fetchone() == (0,), 'EXISTING_INTAKE_NOT_LEGACY_V1')


def _fingerprints(cur):
    results = {}
    for table in TABLES:
        # Drop only the newly added discriminator. JSON contents remain hashed.
        expression = "to_jsonb(t)-'protocol_version'" if table == 'v8_intake_states' else 'to_jsonb(t)'
        cur.execute("/* v8-mode:fingerprint:" + table + " */ SELECT count(*),"
                    "encode(sha256(convert_to(COALESCE(string_agg(h,'' ORDER BY h),''),'UTF8')),'hex') "
                    "FROM (SELECT encode(sha256(convert_to((" + expression + ")::text,'UTF8')),'hex') h "
                    "FROM nexus_v7_test." + table + ' t) row_hashes')
        count, digest = cur.fetchone()
        require(type(count) is int and count >= 0 and type(digest) is str
                and re.fullmatch('[0-9a-f]{64}', digest) is not None, 'FINGERPRINT_UNAVAILABLE')
        results[table] = {'rows': count, 'sha256': digest}
    return results


def _protected(cur, *, disposable=False):
    cur.execute("/* v8-mode:protected */ SELECT session_id,phase,generation,revision "
                "FROM nexus_v7_test.v8_session_sessions WHERE session_id=ANY(%s) ORDER BY session_id",
                (list(PROTECTED),))
    rows = cur.fetchall()
    if not disposable:
        phases = {row[0]: row[1] for row in rows}
        require(len(rows) == len(PROTECTED_ALLOWED) and phases.keys() == PROTECTED_ALLOWED.keys()
                and all(phases[name] in allowed for name, allowed in PROTECTED_ALLOWED.items()),
                'PROTECTED_SESSION_PHASE_UNEXPECTED')
    return [{'session': 'previous' if identity.endswith('20261119-a') else 'current',
             'phase': phase, 'generation': generation, 'revision': revision}
            for identity, phase, generation, revision in rows]


def _runtime_grants(cur, *, after=False):
    cur.execute("/* v8-mode:grants */ SELECT c.relname,p.name FROM pg_class c "
                "JOIN pg_namespace n ON n.oid=c.relnamespace "
                "CROSS JOIN unnest(ARRAY['SELECT','INSERT','UPDATE','DELETE','TRUNCATE','REFERENCES','TRIGGER']) p(name) "
                "WHERE n.nspname='nexus_v7_test' AND c.relname=ANY(%s) "
                "AND has_table_privilege('nexus_v6_runtime',c.oid,p.name)",
                (list(TABLES + (NEW_TABLES if after else ())),))
    return set(cur.fetchall())


def run(environ=None, *, apply=False, disposable=False, connect=None, root=ROOT):
    env = os.environ if environ is None else environ
    report = {'status': 'BLOCKED', 'apply_requested': apply, 'committed': False,
              'database': 'v7_disposable' if disposable else DATABASE,
              'sql_sha256': SQL_SHA256, 'voice_mode_enabled': False}
    conn = None
    commit_started = False
    try:
        require(type(apply) is bool and type(disposable) is bool, 'EXPLICIT_BOOLEAN_MODE_REQUIRED')
        require(env.get('NEXUS_V8_INTAKE_MODE_ENABLED', '').strip().upper() in ('', 'NO', 'OFF', 'FALSE', '0'),
                'VOICE_MODE_MUST_REMAIN_OFF')
        body = migration_body(root)
        dsn = env.get('NEXUS_CATALOG_DATABASE_URL')
        require(approved_dsn(dsn) and unquote(urlsplit(dsn).username or '') == OWNER, 'PRIVATE_OWNER_DSN_REQUIRED')
        if connect is None:
            import psycopg
            connect = psycopg.connect
        tls = parse_qs(urlsplit(dsn).query).get('sslmode', ['require'])[0]
        options = '-c statement_timeout=15000 -c lock_timeout=2000'
        if not apply:
            options += ' -c default_transaction_read_only=on'
        conn = connect(dsn, dbname=report['database'], autocommit=False, sslmode=tls,
                       require_auth='scram-sha-256', connect_timeout=5, options=options)
        with conn.cursor() as cur:
            # Apply snapshots are taken only after all protected tables are
            # locked. READ COMMITTED prevents the identity query from freezing
            # an older row snapshot while a concurrent writer finishes.
            cur.execute('SET TRANSACTION ISOLATION LEVEL ' +
                        ('READ COMMITTED, READ WRITE' if apply else 'REPEATABLE READ, READ ONLY'))
            cur.execute("SET LOCAL timezone='UTC'")
            cur.execute("SET LOCAL search_path=pg_catalog")
            cur.execute("/* v8-mode:identity */ SELECT current_database(),current_user,session_user,"
                        "current_setting('transaction_read_only'),to_regprocedure('pg_catalog.sha256(bytea)') IS NOT NULL")
            require(cur.fetchone() == (report['database'], OWNER, OWNER, 'off' if apply else 'on', True),
                    'DATABASE_IDENTITY_OR_TRANSACTION_MISMATCH')
            if apply:
                cur.execute('LOCK TABLE ' + ','.join('nexus_v7_test.' + table for table in TABLES)
                            + ' IN ACCESS EXCLUSIVE MODE')
            _schema(cur)
            _legacy_rows(cur)
            before = _fingerprints(cur)
            sessions = _protected(cur, disposable=disposable)
            grants = _runtime_grants(cur)
            report.update(before=before, protected_sessions=sessions)
            if not apply:
                report['status'] = 'PLAN_READY'
            else:
                cur.execute(body)
                _schema(cur, after=True)
                _legacy_rows(cur, after=True)
                after = _fingerprints(cur)
                require(before == after, 'EXISTING_ROWS_CHANGED')
                require(sessions == _protected(cur, disposable=disposable), 'PROTECTED_SESSIONS_CHANGED')
                cur.execute('/* v8-mode:new-counts */ SELECT '
                            '(SELECT count(*) FROM nexus_v7_test.v8_intake_voice),'
                            '(SELECT count(*) FROM nexus_v7_test.v8_intake_audio_outbox)')
                require(cur.fetchone() == (0, 0), 'NEW_TABLES_NOT_EMPTY')
                require(_runtime_grants(cur, after=True) == grants | {('v8_intake_audio_outbox', 'SELECT')},
                        'RUNTIME_GRANTS_CHANGED_UNEXPECTEDLY')
                cur.execute("/* v8-mode:public */ SELECT count(*) FROM pg_class c "
                            "JOIN pg_namespace n ON n.oid=c.relnamespace "
                            "CROSS JOIN LATERAL aclexplode(COALESCE(c.relacl,acldefault('r',c.relowner))) a "
                            "WHERE n.nspname='nexus_v7_test' AND c.relname=ANY(%s) AND a.grantee=0",
                            (list(NEW_TABLES),))
                require(cur.fetchone() == (0,), 'PUBLIC_GRANTS_UNEXPECTED')
                report.update(after=after, existing_rows_preserved=True, new_tables_empty=True)
        if apply:
            commit_started = True
            conn.commit()
            report.update(status='APPLIED', committed=True)
        else:
            conn.rollback()
    except Denied as exc:
        report.update(status='BLOCKED', reason=str(exc))
    except Exception:
        report.update(status='COMMIT_UNVERIFIED' if commit_started else 'FAILED',
                      reason='DATABASE_RESULT_UNVERIFIED' if commit_started else 'CHECK_OR_DATABASE_ERROR')
        if commit_started:
            report['committed'] = None
    finally:
        if conn is not None:
            if report['status'] not in ('APPLIED', 'PLAN_READY'):
                try:
                    conn.rollback()
                except Exception:
                    pass
            try:
                conn.close()
            except Exception:
                pass
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true', help='Apply the pinned migration in one transaction')
    parser.add_argument('--disposable', action='store_true', help='Target only the existing v7_disposable database')
    args = parser.parse_args()
    report = run(apply=args.apply, disposable=args.disposable)
    print(json.dumps(report, sort_keys=True), flush=True)
    return 0 if report['status'] in ('PLAN_READY', 'APPLIED') else 2


if __name__ == '__main__':
    raise SystemExit(main())
