"""Owner-authorized, test-only refresh schema setup; no tokens, policies or network changes."""
import json
import os
import sys

DATABASE = 'nexus_whatsapp_inbox_teste'
ADMIN = 'nexus_inbox_teste'
ROLE = 'nexus_pilot_runtime_v1'
SERVICE = 'srv-dbqjc0ec6qcc73fh2mag'
DDL = "CREATE TABLE public.nexus_family_pilot_window_history (\n    run_id TEXT PRIMARY KEY,\n    clinic_id TEXT NOT NULL,\n    opens_at TIMESTAMPTZ NOT NULL,\n    closes_at TIMESTAMPTZ NOT NULL,\n    duration_seconds INTEGER NOT NULL CHECK (duration_seconds IN (300,7200)),\n    source_created_at TIMESTAMPTZ NOT NULL,\n    previous_run_id TEXT REFERENCES public.nexus_family_pilot_window_history(run_id),\n    actor_id TEXT NOT NULL,\n    approval_id TEXT NOT NULL,\n    reason TEXT NOT NULL,\n    recorded_at TIMESTAMPTZ NOT NULL,\n    CHECK (closes_at=opens_at+duration_seconds*INTERVAL '1 second'),\n    UNIQUE(clinic_id,run_id)\n);\nCREATE FUNCTION public.nexus_reject_window_history_mutation() RETURNS trigger\nLANGUAGE plpgsql AS $$ BEGIN\n    RAISE EXCEPTION 'Window history is immutable';\nEND $$;\nCREATE TRIGGER immutable_window_history BEFORE UPDATE OR DELETE\nON public.nexus_family_pilot_window_history FOR EACH ROW\nEXECUTE FUNCTION public.nexus_reject_window_history_mutation();\nCREATE TRIGGER immutable_window_history_truncate BEFORE TRUNCATE\nON public.nexus_family_pilot_window_history FOR EACH STATEMENT\nEXECUTE FUNCTION public.nexus_reject_window_history_mutation();\nCREATE SCHEMA nexus_pilot_refresh_v1;\nCREATE TABLE nexus_pilot_refresh_v1.fences (\n lock_anchor BOOLEAN NOT NULL DEFAULT TRUE CHECK(lock_anchor IS TRUE),\n group_id BYTEA PRIMARY KEY CHECK(octet_length(group_id)=32),\n clinic_id TEXT NOT NULL, run_id TEXT NOT NULL,\n generation BIGINT NOT NULL CHECK(generation>0),\n state TEXT NOT NULL CHECK(state IN ('RUNNING','DRAINING','DRAINED','REFRESHING','UNKNOWN','CLOSED')),\n owner_nonce TEXT, maintenance_until TIMESTAMPTZ,\n authority_until TIMESTAMPTZ NOT NULL,\n read_refresh_authorized BOOLEAN NOT NULL DEFAULT FALSE,\n write_refresh_authorized BOOLEAN NOT NULL DEFAULT FALSE,\n refresh_ready_until TIMESTAMPTZ, custodian_nonce TEXT,\n FOREIGN KEY(clinic_id,run_id) REFERENCES public.nexus_family_pilot_window_history(clinic_id,run_id),\n CHECK ((state='RUNNING' AND owner_nonce IS NULL AND maintenance_until IS NULL)\n     OR (state<>'RUNNING' AND owner_nonce IS NOT NULL AND maintenance_until IS NOT NULL)),\n CHECK (owner_nonce IS NULL OR owner_nonce ~ '^[0-9a-f]{64}$')\n);\nCREATE TABLE nexus_pilot_refresh_v1.operations (\n group_id BYTEA NOT NULL REFERENCES nexus_pilot_refresh_v1.fences(group_id),\n operation_id TEXT NOT NULL CHECK(operation_id ~ '^[0-9a-f]{64}$'),\n generation BIGINT NOT NULL CHECK(generation>0),\n kind TEXT NOT NULL CHECK(kind IN ('request','worker')),\n started_at TIMESTAMPTZ NOT NULL,\n PRIMARY KEY(group_id,operation_id)\n);\n"
ACL = """
REVOKE ALL ON public.nexus_family_pilot_window_history FROM PUBLIC;
REVOKE ALL ON FUNCTION public.nexus_reject_window_history_mutation() FROM PUBLIC;
REVOKE ALL ON SCHEMA nexus_pilot_refresh_v1 FROM PUBLIC;
REVOKE ALL ON ALL TABLES IN SCHEMA nexus_pilot_refresh_v1 FROM PUBLIC;
GRANT USAGE ON SCHEMA nexus_pilot_refresh_v1 TO nexus_pilot_runtime_v1;
GRANT SELECT(group_id,state) ON nexus_pilot_refresh_v1.fences TO nexus_pilot_runtime_v1;
GRANT SELECT(group_id) ON nexus_pilot_refresh_v1.operations TO nexus_pilot_runtime_v1;
"""


def _target(cur):
    cur.execute("SELECT current_database()=%s,current_user=%s,session_user=%s",
                (DATABASE, ADMIN, ADMIN))
    if cur.fetchone() != (True, True, True):
        raise ValueError()
    cur.execute("SELECT NOT rolsuper AND NOT rolbypassrls AND NOT rolcreaterole "
                "AND NOT rolcreatedb AND NOT EXISTS(SELECT 1 FROM pg_auth_members WHERE member=r.oid) "
                "FROM pg_roles r WHERE rolname=%s", (ROLE,))
    if cur.fetchone() != (True,):
        raise ValueError()


def _verify(cur):
    _target(cur)
    cur.execute("SELECT (SELECT count(*)=0 FROM public.nexus_family_pilot_window_history),"
                "(SELECT count(*)=0 FROM nexus_pilot_refresh_v1.fences),"
                "(SELECT count(*)=0 FROM nexus_pilot_refresh_v1.operations)")
    if cur.fetchone() != (True, True, True):
        raise ValueError()
    cur.execute("SELECT has_schema_privilege(%s,'nexus_pilot_refresh_v1','USAGE'),"
                "NOT has_schema_privilege(%s,'nexus_pilot_refresh_v1','CREATE')", (ROLE, ROLE))
    if cur.fetchone() != (True, True):
        raise ValueError()
    for table, columns in (
        ('nexus_pilot_refresh_v1.fences', ('group_id','state')),
        ('nexus_pilot_refresh_v1.operations', ('group_id',))):
        for column in columns:
            cur.execute("SELECT has_column_privilege(%s,%s,%s,'SELECT')", (ROLE, table, column))
            if cur.fetchone() != (True,):
                raise ValueError()
        for privilege in ('INSERT','UPDATE','DELETE','TRUNCATE','TRIGGER','REFERENCES'):
            cur.execute("SELECT has_table_privilege(%s,%s,%s)", (ROLE, table, privilege))
            if cur.fetchone() != (False,):
                raise ValueError()
        cur.execute("SELECT relowner<>(SELECT oid FROM pg_roles WHERE rolname=%s),"
                    "NOT has_any_column_privilege(%s,%s,'UPDATE') "
                    "FROM pg_class WHERE oid=%s::regclass", (ROLE, ROLE, table, table))
        if cur.fetchone() != (True, True):
            raise ValueError()


def verify(connect):
    with connect() as con:
        with con.cursor() as cur:
            cur.execute('SET TRANSACTION READ ONLY')
            cur.execute("SET LOCAL statement_timeout='5s'")
            _verify(cur)
            con.rollback()
    return True


def apply(connect, *, commit=True):
    if type(commit) is not bool:
        raise ValueError()
    con = None
    commit_started = False
    try:
        con = connect()
        if con.autocommit is not False:
            raise ValueError()
        with con.cursor() as cur:
            cur.execute("SET LOCAL statement_timeout='10s'")
            cur.execute("SET LOCAL lock_timeout='2s'")
            cur.execute("SET LOCAL idle_in_transaction_session_timeout='15s'")
            cur.execute("SET LOCAL search_path=pg_catalog,public")
            _target(cur)
            # Reject any existing schema/history rather than repair or overwrite it.
            cur.execute("SELECT to_regnamespace('nexus_pilot_refresh_v1') IS NULL,"
                        "to_regclass('public.nexus_family_pilot_window_history') IS NULL,"
                        "to_regprocedure('public.nexus_reject_window_history_mutation()') IS NULL")
            if cur.fetchone() != (True, True, True):
                raise ValueError()
            cur.execute(DDL)
            cur.execute(ACL)
            _verify(cur)
        if not commit:
            con.rollback()
            con.close()
            con = None
            with connect() as check:
                with check.cursor() as cur:
                    cur.execute('SET TRANSACTION READ ONLY')
                    _target(cur)
                    cur.execute("SELECT to_regnamespace('nexus_pilot_refresh_v1') IS NULL,"
                                "to_regclass('public.nexus_family_pilot_window_history') IS NULL")
                    if cur.fetchone() != (True, True):
                        raise ValueError()
                    check.rollback()
            return {'outcome':'CONTROLS_REHEARSAL_ROLLED_BACK','runtime_select_only_verified':True,
                    'database_written':False,'calendar_read_performed':False}
        commit_started = True
        con.commit()
        con.close()
        con = None
        verify(connect)
        return {'outcome':'CONTROLS_COMMITTED_AND_READ_BACK','empty_controls_verified':True,
                'runtime_select_only_verified':True,'tokens_changed':False,
                'policy_changed':False,'calendar_read_performed':False}
    except Exception:
        if con is not None:
            try: con.rollback()
            except Exception: pass
        return {'outcome':'UNKNOWN_RECONCILE_NO_RETRY' if commit_started else 'REJECTED_NO_COMMIT',
                'calendar_read_performed':False}
    finally:
        if con is not None:
            try: con.close()
            except Exception: pass


def main():
    modes = {'--apply-approved-test-read-controls':True, '--rehearse-approved-test-read-controls':False}
    if len(sys.argv) != 2 or sys.argv[1] not in modes:
        return 2
    try:
        if os.environ.get('RENDER_SERVICE_ID') != SERVICE:
            raise ValueError()
        import psycopg
        dsn = os.environ.pop('PILOT_DATABASE_ADMIN_DSN')
        def connect():
            return psycopg.connect(dsn, sslmode='require', require_auth='scram-sha-256',
                connect_timeout=5, autocommit=False)
        result = apply(connect, commit=modes[sys.argv[1]])
    except Exception:
        result = {'outcome':'REJECTED_NO_COMMIT','calendar_read_performed':False}
    print('TEST_READ_CONTROLS ' + json.dumps(result,sort_keys=True),flush=True)
    return 0 if result['outcome'] in ('CONTROLS_COMMITTED_AND_READ_BACK','CONTROLS_REHEARSAL_ROLLED_BACK') else 1


if __name__ == '__main__':
    raise SystemExit(main())
