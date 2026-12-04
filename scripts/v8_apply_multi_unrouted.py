"""One-shot, idempotent application of migrations/v8_multi_unrouted.sql by the worker (owner role).

Authorized by the owner (Lucas) in chat on 2026-12-03 as the only route that neither opens the database network
nor adds a service. Safety rails:
- runs only when NEXUS_V8_APPLY_MIGRATION == 'v8_multi_unrouted' AND the process is the private worker;
- executes only the reviewed file: its SHA-256 is pinned here, any other content is refused;
- preserves signed history, upgrades the payload constraint and exact-replay arbiter, adds owner-only recovery;
- verifies the final grants and logs fixed codes only (never SQL text, DSNs or exception text).
Remove the environment variable after the first success: leaving it set is idempotent but reapplies the grant and opens an
owner connection on every boot.
"""
import hashlib
from pathlib import Path

import re

MIGRATION = Path(__file__).resolve().parents[1] / 'migrations' / 'v8_multi_unrouted.sql'
MIGRATION_SHA256 = '4ebfab05d1737174a4a72a4b1fb2359c0b36683626e92f070804cfe670976352'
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
                            "WHERE table_schema='nexus_v7_test' AND table_name IN ('v8_multi_unrouted_inbox','v8_multi_unrouted_done','v8_multi_unrouted_recovery','v8_multi_unrouted_receipts') "
                            "AND grantee NOT IN (current_user,'nexus_v6_runtime') ")
                other_grantees = cur.fetchone()[0]
            from nexus_integrado.nexus_adaptacao.v6_google_write_connection import v7_runtime_grants_allowed
            if (not v7_runtime_grants_allowed(granted) or not {('v8_multi_unrouted_inbox', 'INSERT'), ('v8_multi_unrouted_receipts','INSERT')} <= set(granted)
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

def schema_ready(connect):
    """Read-only catalog preflight; works with the restricted receiver role."""
    required = {
        'v8_multi_unrouted_inbox': {'event_digest', 'clinic_id', 'sender_digest',
            'phone_id', 'raw_body', 'raw_sha256', 'signature', 'message_at', 'created_at','archived_at'},
        'v8_multi_unrouted_done': {'event_digest', 'outcome', 'intake_id', 'done_at'},
        'v8_multi_unrouted_receipts': {'event_digest','raw_sha256'},
        'v8_attendance_attempt': {'attendance_id','kind','clinic_id','calendar_id','phone_id','attempt_id','created_at'},
        'v8_attendance_review': {'attendance_id','kind','clinic_id','calendar_id','phone_id','failure_code','created_at'},
        'v8_expired_intake_review': {'intake_id','event_digest','reason','created_at'},
        'v8_multi_unrouted_recovery': {'event_digest','state','reason','retry_at','notice_state','attempt_count'},
        'v8_intake_states': {'intake_id','clinic_id','calendar_id','sender_digest','binding_json','expires_at','protocol_version','revision','state_json'},
        'v8_intake_inbox': {'intake_id','event_digest','raw','raw_sha256','signature'},
        'v8_intake_events': {'intake_id','event_ref','inbox_event_digest','data_json'},
        'v8_intake_outbox': {'intake_id','message_key','state','provider_id'},
        'v8_session_sessions': {'session_id','clinic_id','calendar_id','sender_digest','binding_json','phase','revision','state_json','fresh_intake_id'},
        'v8_session_inbox': {'session_id','event_digest','raw','raw_sha256','signature'},
        'v8_session_events': {'session_id','event_ref','event_kind','inbox_event_digest','data_json'},
        'v8_session_outbox': {'session_id','message_key','state','provider_id'},
        'v8_session_booking_claims': {'session_id','run_id','operation_ref','status','event_id','verified_at'},
        'v8_session_epochs': {'session_id','epoch_id','purpose','phase','config_json','policy_revision','outcome_json'},
    }
    conn = connect()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT c.relname,a.attname FROM pg_catalog.pg_class c "
                        "JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace "
                        "JOIN pg_catalog.pg_attribute a ON a.attrelid=c.oid "
                        "WHERE n.nspname='nexus_v7_test' AND c.relkind IN ('r','p') "
                        "AND a.attnum>0 AND NOT a.attisdropped")
            found = {}
            for table, column in cur.fetchall():
                found.setdefault(table, set()).add(column)
            if any(not cols <= found.get(table, set()) for table, cols in required.items()):
                return False
            # The presence of tables alone does not prove the reviewed
            # migration revision. Require its validated constraints, enabled
            # fingerprint trigger and the immutable signed-history triggers.
            cur.execute("SELECT conname,pg_get_constraintdef(oid) FROM pg_catalog.pg_constraint "
                        "WHERE conrelid='nexus_v7_test.v8_multi_unrouted_inbox'::regclass AND convalidated")
            constraints=dict(cur.fetchall())
            if ('32768' not in constraints.get('v8_multi_unrouted_inbox_raw_body_check','')
                    or 'archived_at' not in constraints.get('v8_multi_unrouted_archive_guard','')):
                return False
            cur.execute("SELECT EXISTS(SELECT 1 FROM pg_catalog.pg_constraint "
                        "WHERE conrelid='nexus_v7_test.v8_multi_unrouted_receipts'::regclass "
                        "AND confrelid='nexus_v7_test.v8_multi_unrouted_inbox'::regclass "
                        "AND contype='f' AND convalidated AND condeferrable AND condeferred "
                        "AND pg_get_constraintdef(oid) LIKE 'FOREIGN KEY (event_digest, raw_sha256)%')")
            if cur.fetchone() != (True,):
                return False
            cur.execute("SELECT t.tgname FROM pg_catalog.pg_trigger t "
                        "JOIN pg_catalog.pg_class c ON c.oid=t.tgrelid "
                        "JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace "
                        "WHERE n.nspname='nexus_v7_test' AND NOT t.tgisinternal AND t.tgenabled IN ('O','A')")
            if not {'v8_multi_unrouted_fingerprint','v8_intake_inbox_immutable','v8_session_inbox_immutable'} <= {r[0] for r in cur.fetchall()}:
                return False
            cur.execute("SELECT EXISTS(SELECT 1 FROM pg_catalog.pg_proc p "
                        "WHERE p.oid=to_regprocedure('nexus_v7_test.v8_mailbox_replay_status(text,text,text,text,text)') "
                        "AND p.prosecdef AND has_function_privilege('nexus_v6_runtime',p.oid,'EXECUTE') "
                        "AND NOT EXISTS(SELECT 1 FROM aclexplode(COALESCE(p.proacl,acldefault('f',p.proowner))) a "
                        "WHERE a.grantee=0 AND a.privilege_type='EXECUTE'))")
            if cur.fetchone()!=(True,):
                return False
            cur.execute("SELECT has_table_privilege('nexus_v6_runtime',%s,'INSERT'),"
                        "has_table_privilege('nexus_v6_runtime',%s,'SELECT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER'),"
                        "has_table_privilege('nexus_v6_runtime',%s,'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER'),"
                        "has_table_privilege('nexus_v6_runtime','nexus_v7_test.v8_multi_unrouted_recovery','SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER'),"
                        "has_table_privilege('nexus_v6_runtime','nexus_v7_test.v8_multi_unrouted_receipts','INSERT'),"
                        "has_table_privilege('nexus_v6_runtime','nexus_v7_test.v8_multi_unrouted_receipts','SELECT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')",
                        (INBOX, INBOX, DONE))
            if cur.fetchone() != (True, False, False, False, True, False):
                return False
            cur.execute("SELECT NOT has_table_privilege('nexus_v6_runtime','nexus_v7_test.v8_attendance_review','SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER') "
                        "AND NOT has_table_privilege('nexus_v6_runtime','nexus_v7_test.v8_expired_intake_review','SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER') "
                        "AND NOT has_table_privilege('nexus_v6_runtime','nexus_v7_test.v8_attendance_attempt','SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')")
            if cur.fetchone()!=(True,):
                return False
            cur.execute("SELECT EXISTS(SELECT 1 FROM pg_catalog.pg_constraint WHERE "
                        "conrelid='nexus_v7_test.v8_expired_intake_review'::regclass AND convalidated "
                        "AND conname='v8_expired_intake_review_reason_check' "
                        "AND pg_get_constraintdef(oid) LIKE '%PROMOTED_INTAKE_UNCONSUMED%')")
            return cur.fetchone()==(True,)
    finally:
        conn.close()


def require_schema(connect, *, log=print):
    try:
        if schema_ready(connect):
            return
        log('V8_STARTUP_SCHEMA_NOT_READY')
    except Exception as error:
        log('V8_STARTUP_SCHEMA_CHECK_FAILED_' + error_code(error))
    raise SystemExit(1)



def native_slot_release_ready(connect):
    """Fail closed on an old or partially applied native booking schema."""
    conn=connect()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT EXISTS(SELECT 1 FROM pg_catalog.pg_index i "
                        "JOIN pg_catalog.pg_class c ON c.oid=i.indexrelid "
                        "WHERE i.indrelid=to_regclass('nexus_v6_test.bookings') "
                        "AND c.relname='v8_one_occupying_slot' AND i.indisunique AND i.indisvalid "
                        "AND i.indisready AND pg_get_expr(i.indpred,i.indrelid)='(released_at IS NULL)') "
                        "AND NOT EXISTS(SELECT 1 FROM pg_catalog.pg_constraint "
                        "WHERE conrelid=to_regclass('nexus_v6_test.bookings') "
                        "AND conname='bookings_clinic_id_calendar_id_slot_id_key')")
            if cur.fetchone()!=(True,):
                return False
            cur.execute("SELECT t.tgname FROM pg_catalog.pg_trigger t "
                        "WHERE t.tgenabled IN ('O','A') AND NOT t.tgisinternal AND "
                        "((t.tgrelid=to_regclass('nexus_v6_test.bookings') AND t.tgname='v8_legacy_slot_release_guard') "
                        "OR (t.tgrelid=to_regclass('nexus_v7_test.v8_booking_current') AND t.tgname='v8_publish_slot_release'))")
            if {r[0] for r in cur.fetchall()}!={'v8_legacy_slot_release_guard','v8_publish_slot_release'}:
                return False
            cur.execute("SELECT to_regclass('nexus_v7_test.v8_slot_waitlist_offers') IS NOT NULL AND to_regclass('nexus_v7_test.v8_waitlist_priority') IS NOT NULL AND "
                        "EXISTS(SELECT 1 FROM pg_catalog.pg_trigger WHERE tgrelid=to_regclass('nexus_v6_test.bookings') "
                        "AND tgname='v8_waitlist_occupancy_guard' AND tgenabled IN ('O','A'))")
            return cur.fetchone()==(True,)
    finally:
        conn.close()


def require_native_slot_release(connect, *, log=print):
    try:
        if native_slot_release_ready(connect):
            return
        log('V8_STARTUP_NATIVE_SLOT_SCHEMA_NOT_READY')
    except Exception as error:
        log('V8_STARTUP_NATIVE_SLOT_SCHEMA_CHECK_FAILED_' + error_code(error))
    raise SystemExit(1)


def require_worker_startup(env, *, log=print):
    """Never consume the queue after an unsuccessful requested migration."""
    from .v6_private_pilot_runtime import WORKER, owner_connection
    status = maybe_apply(env, log=log)
    if status not in ('APPLIED', 'SKIPPED') or (env.get(FLAG) and status != 'APPLIED'):
        log('V8_STARTUP_MIGRATION_BLOCKED')
        raise SystemExit(1)
    if env.get('NEXUS_V8_MULTI_PATIENT') == 'YES':
        if env.get('RENDER_SERVICE_ID') != WORKER:
            log('V8_STARTUP_WORKER_ID_MISMATCH')
            raise SystemExit(1)
        require_schema(lambda: owner_connection(env), log=log)
    if env.get('NEXUS_V8_NATIVE_SCHEMA_READY')=='YES' and env.get('NEXUS_V8_BOOKING_CHANGES_ENABLED')=='YES':
        if env.get('RENDER_SERVICE_ID')!=WORKER:
            log('V8_STARTUP_WORKER_ID_MISMATCH')
            raise SystemExit(1)
        require_native_slot_release(lambda:owner_connection(env),log=log)
