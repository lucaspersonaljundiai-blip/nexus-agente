"""Review/apply the two pinned native V8 migrations; PLAN is read-only.

Uses only the existing private owner DSN. No message, provider operation,
bootstrap, role creation, flag activation, schema repair or automatic retry.
Both migrations and all preservation/ACL checks share one transaction. An
uncertain COMMIT is reported explicitly and must never be retried blindly.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
from urllib.parse import parse_qs, unquote, urlsplit

from nexus_integrado.nexus_adaptacao.v6_google_write_connection import v7_runtime_grants_allowed
from . import v8_apply_intake_mode as installed
from .v6_google_storage_metadata_probe import approved_dsn


DATABASE, OWNER, ROOT = installed.DATABASE, installed.OWNER, installed.ROOT
Denied, require = installed.Denied, installed.require
SQL_HASHES = {
    'v8_booking_changes.sql': '60387b0764f54b5bd448c93a48c7c762fb0ec3a5e37aafbcfbc3d268b81beca8',
    'v8_session_briefing.sql': 'e767fa6bd1ad57d0e432d237b80935fc0100b98def924b4a4ad7f74efdfff872',
}
# The two audio objects are inspected in the installed, pinned mode schema.
TABLES = installed.TABLES + installed.NEW_TABLES
NEW_TABLES = ('v8_booking_current', 'v8_change_operations', 'v8_change_inbox',
              'v8_change_events', 'v8_change_outbox', 'v8_session_briefings',
              'v8_session_briefing_deliveries', 'v8_slot_waitlist_offers', 'v8_waitlist_priority')
INCREMENTAL_TABLES = ('v8_slot_waitlist_offers', 'v8_waitlist_priority')
BASE_NATIVE_TABLES = tuple(name for name in NEW_TABLES if name not in INCREMENTAL_TABLES)
NEW_VIEWS = ('v8_change_receipt_routes',)
BASE_BOOKING_SQL_HASH = 'cc844edc9c2d85385283747b894da41dca4d0bd8b2bafccc7ae77367aecbe774'
INCREMENTAL_FILE = 'v8_booking_changes_incremental_20261204.sql'
INCREMENTAL_BOUNDARY = '\n-- V8 verified cancellation:'
NEW_GRANTS = {('v8_session_briefings', 'SELECT'), ('v8_change_receipt_routes', 'SELECT')}
OFF_FLAGS = ('NEXUS_V8_BOOKING_CHANGES_ENABLED', 'NEXUS_V8_NATIVE_CANCEL_APPROVED',
             'NEXUS_V8_NATIVE_RESCHEDULE_APPROVED', 'NEXUS_V8_BRIEFING_ENABLED',
             'NEXUS_V8_NATIVE_SCHEMA_READY', 'NEXUS_V8_INTAKE_MODE_ENABLED')
NEW_TRIGGERS = {
    ('v8_booking_current', 'v8_booking_current_guard'): ('v8_booking_current_guard', 31),
    ('v8_change_operations', 'v8_change_operation_guard'): ('v8_change_operation_guard', 31),
    ('v8_change_inbox', 'v8_change_inbox_immutable'): ('v8_change_immutable_history', 27),
    ('v8_change_events', 'v8_change_events_immutable'): ('v8_change_immutable_history', 27),
    ('v8_change_outbox', 'v8_change_outbox_once'): ('v8_change_outbox_once', 27),
    ('v8_session_briefings', 'v8_briefing_once'): ('v8_briefing_once', 31),
    ('v8_session_briefing_deliveries', 'v8_briefing_delivery_immutable'):
        ('v8_briefing_delivery_immutable', 27),
    ('v8_booking_current', 'v8_publish_slot_release'): ('v8_publish_slot_release', 17),
    ('v8_slot_waitlist_offers', 'v8_waitlist_immutable'): ('v8_change_immutable_history', 27),
    ('v8_waitlist_priority', 'v8_waitlist_priority_immutable'): ('v8_change_immutable_history', 27),
    ('bookings', 'v8_legacy_slot_release_guard'): ('v8_legacy_slot_release_guard', 23),
    ('bookings', 'v8_waitlist_occupancy_guard'): ('v8_waitlist_occupancy_guard', 7),
}
LEGACY_TRIGGER_NAMES = ('v8_legacy_slot_release_guard', 'v8_waitlist_occupancy_guard')
FUNCTION_SETTINGS = {
    'v8_legacy_slot_release_guard': (False, ['search_path=pg_catalog, pg_temp']),
    'v8_publish_slot_release': (False, ['search_path=pg_catalog, pg_temp']),
    'v8_waitlist_occupancy_guard': (True, ['search_path=pg_catalog, pg_temp']),
}
FK_TARGETS = {
    ('v8_booking_current', ('session_id',), 'v8_session_booking_claims', ('session_id',), False, False),
    ('v8_booking_current', ('session_id','pending_change_id'), 'v8_change_operations', ('session_id','change_id'), True, True),
    ('v8_booking_current', ('session_id','source_change_id'), 'v8_change_operations', ('session_id','change_id'), True, True),
    ('v8_change_operations', ('session_id',), 'v8_booking_current', ('session_id',), False, False),
    ('v8_change_operations', ('session_id','request_event_digest'), 'v8_session_inbox', ('session_id','event_digest'), False, False),
    ('v8_change_inbox', ('change_id',), 'v8_change_operations', ('change_id',), False, False),
    ('v8_change_inbox', ('session_id','change_id'), 'v8_change_operations', ('session_id','change_id'), False, False),
    ('v8_change_inbox', ('session_id','event_digest'), 'v8_session_inbox', ('session_id','event_digest'), False, False),
    ('v8_change_events', ('change_id',), 'v8_change_operations', ('change_id',), False, False),
    ('v8_change_events', ('change_id','event_digest'), 'v8_change_inbox', ('change_id','event_digest'), False, False),
    ('v8_change_outbox', ('change_id',), 'v8_change_operations', ('change_id',), False, False),
    ('v8_session_briefings', ('session_id',), 'v8_session_booking_claims', ('session_id',), False, False),
    ('v8_session_briefing_deliveries', ('source_session_id','event_digest'), 'v8_session_inbox', ('session_id','event_digest'), False, False),
    ('v8_slot_waitlist_offers', ('session_id',), 'v8_session_sessions', ('session_id',), False, False),
    ('v8_slot_waitlist_offers', ('change_id','event_ref'), 'v8_change_events', ('change_id','event_ref'), False, False),
    ('v8_waitlist_priority', ('session_id',), 'v8_session_sessions', ('session_id',), False, False),
}


def migration_bodies(root=ROOT):
    result = {}
    for filename, expected in SQL_HASHES.items():
        source = (Path(root) / 'migrations' / filename).read_bytes()
        require(hashlib.sha256(source).hexdigest() == expected, 'SQL_HASH_MISMATCH')
        text = source.decode('utf-8')
        boundaries = list(re.finditer(r'(?m)^(BEGIN|COMMIT);$', text))
        require(len(boundaries) == 2 and [m.group(1) for m in boundaries] == ['BEGIN', 'COMMIT'],
                'SQL_TRANSACTION_WRAPPER_INVALID')
        first, last = boundaries
        require(all(not line.strip() or line.lstrip().startswith('--')
                    for line in text[:first.start()].splitlines())
                and not text[last.end():].strip(), 'SQL_TRANSACTION_WRAPPER_INVALID')
        result[filename] = text[first.end():last.start()]
    return result


def incremental_body(root=ROOT):
    # Validate both the reviewed full source and the exact previously pinned
    # prefix. A changed prefix must not be silently reapplied to old history.
    migration_bodies(root)
    raw = (Path(root) / 'migrations' / 'v8_booking_changes.sql').read_bytes()
    marker = INCREMENTAL_BOUNDARY.encode()
    require(raw.count(marker) == 1, 'INCREMENTAL_BOUNDARY_MISMATCH')
    prefix, suffix = raw.split(marker, 1)
    require(hashlib.sha256(prefix + b'COMMIT;\n').hexdigest() == BASE_BOOKING_SQL_HASH,
            'INCREMENTAL_BASE_HASH_MISMATCH')
    expected = b'BEGIN;\n' + marker + suffix
    actual = (Path(root) / 'migrations' / INCREMENTAL_FILE).read_bytes()
    require(actual == expected and actual.endswith(b'COMMIT;\n'), 'INCREMENTAL_SQL_HASH_MISMATCH')
    return actual.decode('utf-8')[len('BEGIN;'):-len('COMMIT;\n')]


def function_hashes(bodies):
    functions = {}
    for body in bodies.values():
        for name, delimiter, source in re.findall(
                r'CREATE OR REPLACE FUNCTION\s+nexus_v7_test\.([a-z_0-9]+)\(\)\s+'
                r'RETURNS\s+trigger\s+LANGUAGE\s+plpgsql\s*'
                r'(?:SECURITY DEFINER\s+)?(?:SET search_path=pg_catalog,pg_temp\s+)?'
                r'AS\s*(\$(?:[A-Za-z_][A-Za-z_0-9]*)?\$)(.*?)\2;',
                body, re.S | re.I):
            require(name not in functions, 'SQL_FUNCTION_AMBIGUOUS')
            functions[name] = hashlib.sha256(source.encode()).hexdigest()
    require(set(functions) == {value[0] for value in NEW_TRIGGERS.values()}, 'SQL_FUNCTIONS_UNEXPECTED')
    return functions


def _new_schema(cur, functions, *, after=False, incremental=False):
    baseline = incremental and not after
    tables = BASE_NATIVE_TABLES if baseline else NEW_TABLES
    expected_functions = ({name: sha for name, sha in functions.items()
                           if name not in FUNCTION_SETTINGS} if baseline else functions if after else {})
    expected_triggers = ({key: value for key, value in NEW_TRIGGERS.items()
                          if key[0] in BASE_NATIVE_TABLES and value[0] not in FUNCTION_SETTINGS}
                         if baseline else NEW_TRIGGERS)
    expected_fks = {row for row in FK_TARGETS if row[0] in tables}
    cur.execute("/* v8-native:objects */ SELECT c.relname,c.relkind,pg_get_userbyid(c.relowner),"
        "pg_get_userbyid(n.nspowner),c.reloptions,c.relrowsecurity,c.relforcerowsecurity "
        "FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace "
        "WHERE n.nspname='nexus_v7_test' AND c.relname=ANY(%s)", (list(NEW_TABLES+NEW_VIEWS),))
    rows = cur.fetchall()
    expected = set(tables+NEW_VIEWS) if after or baseline else set()
    require(len(rows) == len(expected) and {row[0] for row in rows} == expected,
            'NATIVE_SCHEMA_PRESENT_OR_INCOMPLETE')
    for name, kind, owner, schema_owner, options, rls, forced in rows:
        require((kind, owner, schema_owner, rls, forced) ==
                ('v' if name in NEW_VIEWS else 'r', OWNER, OWNER, False, False),
                'NATIVE_OWNER_KIND_OR_POLICY_MISMATCH')
        require(options == ['security_barrier=true'] if name in NEW_VIEWS else options is None,
                'NATIVE_RELATION_OPTIONS_MISMATCH')
    cur.execute("/* v8-native:functions */ SELECT p.proname,p.pronargs,p.prosecdef,p.proconfig,"
        "pg_get_userbyid(p.proowner),encode(sha256(convert_to(p.prosrc,'UTF8')),'hex') "
        "FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace "
        "WHERE n.nspname='nexus_v7_test' AND p.proname=ANY(%s)", (list(functions),))
    rows = cur.fetchall()
    require(len(rows) == len(expected_functions)
        and {row[0] for row in rows} == set(expected_functions)
        and all((arity, security, config, owner, sha) ==
                (0, *FUNCTION_SETTINGS.get(name, (False, None)), OWNER, expected_functions[name])
                for name, arity, security, config, owner, sha in rows),
        'NATIVE_FUNCTION_IDENTITY_MISMATCH')
    if not after and not baseline:
        return
    cur.execute("/* v8-native:triggers */ SELECT c.relname,t.tgname,p.proname,t.tgtype,t.tgenabled,"
        "t.tgqual IS NULL,t.tgnargs,n.nspname FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid "
        "JOIN pg_namespace cn ON cn.oid=c.relnamespace JOIN pg_proc p ON p.oid=t.tgfoid "
        "JOIN pg_namespace n ON n.oid=p.pronamespace WHERE NOT t.tgisinternal AND "
        "((cn.nspname='nexus_v7_test' AND c.relname=ANY(%s)) OR "
        "(cn.nspname='nexus_v6_test' AND c.relname='bookings' AND t.tgname=ANY(%s)))",
        (list(NEW_TABLES), list(LEGACY_TRIGGER_NAMES)))
    triggers = {(table, name): (fn, kind, enabled, unqualified, nargs, schema)
                for table, name, fn, kind, enabled, unqualified, nargs, schema in cur.fetchall()}
    require(set(triggers) == set(expected_triggers) and all(triggers[key][:2] == value
        and triggers[key][2] in ('O','A') and triggers[key][3:] == (True,0,'nexus_v7_test')
        for key, value in expected_triggers.items()), 'NATIVE_TRIGGERS_MISMATCH')
    cur.execute("/* v8-native:foreign-keys */ SELECT c.relname,"
        "ARRAY(SELECT a.attname FROM unnest(k.conkey) WITH ORDINALITY q(num,ord) "
        "JOIN pg_attribute a ON a.attrelid=k.conrelid AND a.attnum=q.num ORDER BY q.ord),"
        "rc.relname,ARRAY(SELECT a.attname FROM unnest(k.confkey) WITH ORDINALITY q(num,ord) "
        "JOIN pg_attribute a ON a.attrelid=k.confrelid AND a.attnum=q.num ORDER BY q.ord),"
        "k.condeferrable,k.condeferred,k.convalidated,rn.nspname,k.confupdtype,k.confdeltype "
        "FROM pg_constraint k JOIN pg_class c ON c.oid=k.conrelid "
        "JOIN pg_namespace n ON n.oid=c.relnamespace JOIN pg_class rc ON rc.oid=k.confrelid "
        "JOIN pg_namespace rn ON rn.oid=rc.relnamespace WHERE n.nspname='nexus_v7_test' "
        "AND c.relname=ANY(%s) AND k.contype='f'", (list(NEW_TABLES),))
    rows = cur.fetchall()
    require(len(rows) == len(expected_fks) and all(row[6:] == (True,'nexus_v7_test','a','a') for row in rows)
        and {(a, tuple(b), c, tuple(d), e, f) for a,b,c,d,e,f,*_ in rows} == expected_fks,
        'NATIVE_FOREIGN_KEY_MISMATCH')
    cur.execute("/* v8-native:pending-index */ SELECT i.indisunique,i.indisvalid,i.indisready,"
        "t.relname,ARRAY(SELECT a.attname FROM unnest(i.indkey) WITH ORDINALITY q(num,ord) "
        "JOIN pg_attribute a ON a.attrelid=i.indrelid AND a.attnum=q.num ORDER BY q.ord),"
        "pg_get_expr(i.indpred,i.indrelid) FROM pg_index i JOIN pg_class c ON c.oid=i.indexrelid "
        "JOIN pg_class t ON t.oid=i.indrelid "
        "WHERE c.oid=to_regclass('nexus_v7_test.v8_change_one_pending')")
    row = cur.fetchone()
    phases = "ARRAY['APPLIED','REJECTED','CONFLICT','EXPIRED','ABORTED']"
    require(row is not None and row[:4] == (True,True,True,'v8_change_operations')
        and row[4] == ['session_id']
        and installed._flat(row[5]) in {installed._flat('phase <> ALL ('+phases+')'),
                                      installed._flat('NOT (phase = ANY ('+phases+'))')},
        'NATIVE_ONE_PENDING_INDEX_MISMATCH')


def _legacy_occupancy(cur, *, after=False):
    """Prove the old slot constraint before DDL and the exact replacement after."""
    cur.execute("/* v8-native:legacy-columns */ SELECT attname,format_type(atttypid,atttypmod),attnotnull "
        "FROM pg_attribute WHERE attrelid='nexus_v6_test.bookings'::regclass AND NOT attisdropped "
        "AND attname IN ('released_at','release_change_id')")
    expected = {('released_at','timestamp with time zone',False), ('release_change_id','text',False)} if after else set()
    require(set(cur.fetchall()) == expected, 'LEGACY_RELEASE_COLUMNS_MISMATCH')
    cur.execute("/* v8-native:legacy-unique */ SELECT k.contype,k.convalidated,i.indisunique,i.indisvalid,"
        "i.indisready,i.indimmediate,ARRAY(SELECT a.attname FROM unnest(k.conkey) WITH ORDINALITY q(num,ord) "
        "JOIN pg_attribute a ON a.attrelid=k.conrelid AND a.attnum=q.num ORDER BY q.ord) "
        "FROM pg_constraint k JOIN pg_index i ON i.indexrelid=k.conindid "
        "WHERE k.conrelid='nexus_v6_test.bookings'::regclass "
        "AND k.conname='bookings_clinic_id_calendar_id_slot_id_key'")
    rows = cur.fetchall()
    require(rows == ([] if after else [('u',True,True,True,True,True,['clinic_id','calendar_id','slot_id'])]),
            'LEGACY_ORIGINAL_UNIQUENESS_MISMATCH')
    cur.execute("/* v8-native:occupancy-index */ SELECT i.indisunique,i.indisvalid,i.indisready,"
        "i.indislive,i.indimmediate,i.indnkeyatts,i.indnatts,i.indexprs IS NULL,"
        "i.indrelid='nexus_v6_test.bookings'::regclass,"
        "ARRAY(SELECT a.attname FROM unnest(i.indkey) WITH ORDINALITY q(num,ord) "
        "JOIN pg_attribute a ON a.attrelid=i.indrelid AND a.attnum=q.num ORDER BY q.ord),"
        "pg_get_expr(i.indpred,i.indrelid) FROM pg_index i "
        "WHERE i.indexrelid=to_regclass('nexus_v6_test.v8_one_occupying_slot')")
    rows = cur.fetchall()
    require((not after and rows == []) or (after and len(rows)==1
        and rows[0][:9] == (True,True,True,True,True,3,3,True,True)
        and rows[0][9] == ['clinic_id','calendar_id','slot_id']
        and type(rows[0][10]) is str and installed._flat(rows[0][10]) == 'released_atISNULL'),
        'LEGACY_OCCUPANCY_INDEX_MISMATCH')
    cur.execute("/* v8-native:release-check */ SELECT contype,convalidated,pg_get_constraintdef(oid) "
        "FROM pg_constraint WHERE conrelid='nexus_v6_test.bookings'::regclass "
        "AND conname='v8_booking_release_pair'")
    rows = cur.fetchall()
    definition = ("CHECK ((released_at IS NULL AND release_change_id IS NULL) OR "
                  "(released_at IS NOT NULL AND release_change_id IS NOT NULL AND state='CONFIRMED'))")
    require((not after and rows == []) or (after and len(rows)==1 and rows[0][:2]==('c',True)
        and installed._boolean_check(rows[0][2]) == installed._boolean_check(definition)),
        'LEGACY_RELEASE_CHECK_MISMATCH')


def _legacy_fingerprint(cur):
    # Preserve all original receipt fields, independent of the newly added NULL columns.
    cur.execute("/* v8-native:legacy-fingerprint */ SELECT count(*),"
        "encode(sha256(convert_to(COALESCE(string_agg(h,'' ORDER BY h),''),'UTF8')),'hex'),"
        "count(*) FILTER (WHERE row_json->>'released_at' IS NOT NULL OR "
        "row_json->>'release_change_id' IS NOT NULL) "
        "FROM (SELECT row_json,encode(sha256(convert_to("
        "(row_json-'released_at'-'release_change_id')::text,'UTF8')),'hex') h "
        "FROM (SELECT to_jsonb(b) row_json FROM nexus_v6_test.bookings b) source) receipts")
    count, sha, released = cur.fetchone()
    require(type(count) is int and count >= 0 and type(sha) is str
            and re.fullmatch('[0-9a-f]{64}',sha) is not None and released == 0,
            'LEGACY_RECEIPT_FINGERPRINT_UNAVAILABLE')
    return {'rows':count,'sha256':sha}


def _fingerprints(cur, tables=TABLES):
    results = {}
    for table in tables:
        cur.execute('/* v8-native:fingerprint:'+table+' */ SELECT count(*),'
            "encode(sha256(convert_to(COALESCE(string_agg(h,'' ORDER BY h),''),'UTF8')),'hex') "
            "FROM (SELECT encode(sha256(convert_to(to_jsonb(t)::text,'UTF8')),'hex') h "
            'FROM nexus_v7_test.'+table+' t) row_hashes')
        count, sha = cur.fetchone()
        require(type(count) is int and count >= 0 and type(sha) is str
                and re.fullmatch('[0-9a-f]{64}', sha) is not None, 'FINGERPRINT_UNAVAILABLE')
        results[table] = {'rows':count, 'sha256':sha}
    return results


def _runtime_grants(cur):
    cur.execute("/* v8-native:grants */ SELECT c.relname,p.name FROM pg_class c "
        "JOIN pg_namespace n ON n.oid=c.relnamespace CROSS JOIN "
        "unnest(ARRAY['SELECT','INSERT','UPDATE','DELETE','TRUNCATE','REFERENCES','TRIGGER']) p(name) "
        "WHERE n.nspname='nexus_v7_test' AND c.relkind IN ('r','p','v','m','f') "
        "AND has_table_privilege('nexus_v6_runtime',c.oid,p.name)")
    return set(cur.fetchall())


def _private_acl(cur, functions):
    cur.execute("/* v8-native:private-acl */ SELECT count(*) FROM pg_class c "
        "JOIN pg_namespace n ON n.oid=c.relnamespace "
        "CROSS JOIN LATERAL aclexplode(COALESCE(c.relacl,acldefault('r',c.relowner))) a "
        "WHERE n.nspname='nexus_v7_test' AND c.relname=ANY(%s) AND a.grantee<>c.relowner "
        "AND (a.grantee<>(SELECT oid FROM pg_roles WHERE rolname='nexus_v6_runtime') "
        "OR a.is_grantable OR a.privilege_type<>'SELECT' OR NOT c.relname=ANY(%s))",
        (list(NEW_TABLES+NEW_VIEWS), [name for name, _ in NEW_GRANTS]))
    require(cur.fetchone() == (0,), 'NATIVE_RELATION_GRANTS_UNEXPECTED')
    cur.execute("/* v8-native:private-functions */ SELECT count(*) FROM pg_proc p "
        "JOIN pg_namespace n ON n.oid=p.pronamespace "
        "CROSS JOIN LATERAL aclexplode(COALESCE(p.proacl,acldefault('f',p.proowner))) a "
        "WHERE n.nspname='nexus_v7_test' AND p.proname=ANY(%s) AND a.grantee<>p.proowner",
        (list(functions),))
    require(cur.fetchone() == (0,), 'NATIVE_FUNCTION_GRANTS_UNEXPECTED')


def _flags_off(env):
    require(all(type(env.get(flag, '')) is str and env.get(flag, '').strip().upper()
                in ('','NO','OFF','FALSE','0') for flag in OFF_FLAGS), 'NATIVE_FEATURES_MUST_REMAIN_OFF')


def run(environ=None, *, apply=False, disposable=False, incremental=False, connect=None, root=ROOT):
    env = os.environ if environ is None else environ
    report = dict(status='BLOCKED', apply_requested=apply, committed=False,
        database='v7_disposable' if disposable else DATABASE, sql_sha256=dict(SQL_HASHES),
        native_effects_enabled=False, incremental=incremental)
    conn, commit_started = None, False
    try:
        require(type(apply) is bool and type(disposable) is bool and type(incremental) is bool,
                'EXPLICIT_BOOLEAN_MODE_REQUIRED')
        # This candidate permits production PLAN, not production incremental APPLY.
        # Remove this interlock only in a separately reviewed release decision.
        require(not (incremental and apply and not disposable), 'INCREMENTAL_PRODUCTION_REVIEW_REQUIRED')
        _flags_off(env)
        bodies = migration_bodies(root)
        functions = function_hashes(bodies)
        existing_tables = TABLES + (BASE_NATIVE_TABLES if incremental else ())
        new_tables = INCREMENTAL_TABLES if incremental else NEW_TABLES
        ddl = (incremental_body(root),) if incremental else tuple(bodies.values())
        if incremental:
            report['incremental_sha256'] = hashlib.sha256(
                (Path(root) / 'migrations' / INCREMENTAL_FILE).read_bytes()).hexdigest()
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
            cur.execute('SET TRANSACTION ISOLATION LEVEL '+
                ('READ COMMITTED, READ WRITE' if apply else 'REPEATABLE READ, READ ONLY'))
            cur.execute("SET LOCAL timezone='UTC'")
            cur.execute('SET LOCAL search_path=pg_catalog')
            cur.execute("/* v8-native:identity */ SELECT current_database(),current_user,session_user,"
                "current_setting('transaction_read_only'),to_regprocedure('pg_catalog.sha256(bytea)') IS NOT NULL")
            require(cur.fetchone() == (report['database'],OWNER,OWNER,'off' if apply else 'on',True),
                'DATABASE_IDENTITY_OR_TRANSACTION_MISMATCH')
            if apply:
                cur.execute('LOCK TABLE '+','.join('nexus_v7_test.'+table for table in existing_tables)+
                            ',nexus_v6_test.bookings IN ACCESS EXCLUSIVE MODE')
            installed._schema(cur, after=True)
            _new_schema(cur, functions, incremental=incremental)
            if incremental:
                _private_acl(cur, functions)
            _legacy_occupancy(cur)
            legacy_before = _legacy_fingerprint(cur)
            before = _fingerprints(cur, existing_tables)
            sessions = installed._protected(cur, disposable=disposable)
            grants = _runtime_grants(cur)
            require(v7_runtime_grants_allowed(grants) is True
                and v7_runtime_grants_allowed(grants | NEW_GRANTS) is True
                and (not incremental or NEW_GRANTS <= grants),
                'DEPLOYED_RUNTIME_ACL_INCOMPATIBLE')
            report.update(before=before, legacy_bookings_before=legacy_before,
                          protected_sessions=sessions, runtime_acl_compatible=True)
            if not apply:
                report['status'] = 'PLAN_READY'
            else:
                _flags_off(env)
                for body in ddl:
                    cur.execute(body)
                installed._schema(cur, after=True)
                _new_schema(cur, functions, after=True)
                _legacy_occupancy(cur, after=True)
                legacy_after = _legacy_fingerprint(cur)
                require(legacy_after == legacy_before, 'LEGACY_RECEIPTS_CHANGED')
                after = _fingerprints(cur, existing_tables)
                require(after == before, 'EXISTING_ROWS_CHANGED')
                require(sessions == installed._protected(cur, disposable=disposable), 'PROTECTED_SESSIONS_CHANGED')
                cur.execute('/* v8-native:new-counts */ '+ ' UNION ALL '.join(
                    "SELECT '"+table+"',count(*) FROM nexus_v7_test."+table for table in new_tables))
                rows = cur.fetchall()
                require(len(rows) == len(new_tables) and dict(rows) == {name:0 for name in new_tables},
                    'NATIVE_TABLES_NOT_EMPTY')
                after_grants = _runtime_grants(cur)
                require(after_grants == grants | NEW_GRANTS and v7_runtime_grants_allowed(after_grants) is True,
                    'RUNTIME_GRANTS_CHANGED_UNEXPECTEDLY')
                _private_acl(cur, functions)
                _flags_off(env)
                report.update(after=after, legacy_bookings_after=legacy_after,
                              existing_rows_preserved=True, new_tables_empty=True)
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
            if report['status'] not in ('APPLIED','PLAN_READY'):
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
    parser.add_argument('--apply', action='store_true', help='Apply both pinned migrations in one transaction')
    parser.add_argument('--disposable', action='store_true', help='Use only the existing v7_disposable database')
    parser.add_argument('--incremental', action='store_true', help='Upgrade the exact installed native baseline; APPLY only in v7_disposable')
    args = parser.parse_args()
    report = run(apply=args.apply, disposable=args.disposable, incremental=args.incremental)
    print(json.dumps(report, sort_keys=True), flush=True)
    return 0 if report['status'] in ('PLAN_READY','APPLIED') else 2


if __name__ == '__main__':
    raise SystemExit(main())
