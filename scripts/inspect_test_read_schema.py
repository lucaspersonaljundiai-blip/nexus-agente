"""Private, read-only test schema inventory. No rows, identities or secrets emitted."""
import json
import os

TABLES = {
    'oauth_tokens_present': 'nexus_oauth_v1.tokens',
    'enrollment_locks_present': 'nexus_oauth_v1.enrollment_locks',
    'read_policy_present': 'nexus_calendar_policy_v1.policies',
    'refresh_fences_present': 'nexus_pilot_refresh_v1.fences',
    'refresh_operations_present': 'nexus_pilot_refresh_v1.operations',
    'pilot_window_history_present': 'public.nexus_family_pilot_window_history',
}
SERVICE = 'srv-dbqjc0ec6qcc73fh2mag'
ROLE = 'nexus_pilot_runtime_v1'


def inspect(connect):
    try:
        with connect() as con:
            with con.cursor() as cur:
                cur.execute('SET TRANSACTION READ ONLY')
                cur.execute("SET LOCAL statement_timeout='5s'")
                cur.execute("SET LOCAL lock_timeout='1s'")
                cur.execute("SELECT current_database()='nexus_whatsapp_inbox_teste',"
                            "current_user='nexus_inbox_teste'")
                if cur.fetchone() != (True, True):
                    raise ValueError()
                result = {'outcome': 'SCHEMA_METADATA_VERIFIED',
                          'test_database_verified': True, 'database_written': False,
                          'read_performed': False}
                cur.execute("SELECT count(*)=1,coalesce(bool_and(valid_until<=clock_timestamp()),FALSE),"
                            "coalesce(bool_and(valid_until='infinity'::timestamptz),FALSE) "
                            "FROM nexus_calendar_policy_v1.policies")
                policy = cur.fetchone()
                result['single_test_policy_verified'] = policy[0] is True
                result['read_policy_expired'] = policy[1] is True
                result['read_policy_until_revoked'] = policy[2] is True
                for key, table in TABLES.items():
                    cur.execute('SELECT to_regclass(%s) IS NOT NULL', (table,))
                    row = cur.fetchone()
                    if row not in ((True,), (False,)):
                        raise ValueError()
                    result[key] = row[0]
                cur.execute('SELECT to_regrole(%s) IS NOT NULL', (ROLE,))
                result['runtime_role_present'] = cur.fetchone() == (True,)
                if result['runtime_role_present']:
                    cur.execute('SELECT rolcanlogin FROM pg_roles WHERE rolname=%s', (ROLE,))
                    result['runtime_login_enabled'] = cur.fetchone() == (True,)
                    cur.execute("SELECT NOT rolsuper AND NOT rolbypassrls "
                                "AND NOT rolcreaterole AND NOT rolcreatedb "
                                "AND NOT EXISTS(SELECT 1 FROM pg_auth_members WHERE member=r.oid) "
                                "FROM pg_roles r WHERE rolname=%s", (ROLE,))
                    result['runtime_role_restricted'] = cur.fetchone() == (True,)
                for key, table, columns in (
                    ('refresh_fences_readable', TABLES['refresh_fences_present'], ('group_id', 'state')),
                    ('refresh_operations_readable', TABLES['refresh_operations_present'], ('group_id',))):
                    present = result['refresh_fences_present' if 'fences' in table else 'refresh_operations_present']
                    allowed = False
                    if present and result['runtime_role_present']:
                        cur.execute("SELECT has_schema_privilege(%s,'nexus_pilot_refresh_v1','USAGE')", (ROLE,))
                        allowed = cur.fetchone() == (True,)
                        for column in columns:
                            cur.execute("SELECT has_column_privilege(%s,%s,%s,'SELECT')", (ROLE, table, column))
                            allowed = allowed and cur.fetchone() == (True,)
                    result[key] = allowed
                con.rollback()
                return result
    except Exception:
        return {'outcome': 'NOT_VERIFIED', 'database_written': False, 'read_performed': False}


def main():
    try:
        if os.environ.get('RENDER_SERVICE_ID') != SERVICE:
            raise ValueError()
        import psycopg
        dsn = os.environ.pop('PILOT_DATABASE_ADMIN_DSN')
        def connect():
            return psycopg.connect(dsn, sslmode='require', require_auth='scram-sha-256',
                connect_timeout=5, autocommit=False,
                options='-c default_transaction_read_only=on -c statement_timeout=5000')
        result = inspect(connect)
    except Exception:
        result = {'outcome': 'NOT_VERIFIED', 'database_written': False, 'read_performed': False}
    print('READ_SCHEMA_INSPECTION ' + json.dumps(result, sort_keys=True), flush=True)
    return 0 if result['outcome'] == 'SCHEMA_METADATA_VERIFIED' else 1


if __name__ == '__main__':
    raise SystemExit(main())
