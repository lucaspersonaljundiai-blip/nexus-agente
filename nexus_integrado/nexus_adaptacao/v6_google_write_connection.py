"""Private V6 WRITE connection. No default DSN, grant, migration or retry."""
from urllib.parse import urlsplit, parse_qs, unquote

DATABASE = 'nexus_whatsapp_inbox_teste'
ROLE = 'nexus_v6_runtime'
HOST = 'dpg-dbqggalbedkc73dhkn30-a'


def v7_runtime_grants_allowed(granted):
    """Pure exact-ACL compatibility gate; never grants a database privilege."""
    granted = set(granted)
    expected = {(table, permission)
                for table in ('conversations', 'outbox', 'inbox', 'media_assets')
                for permission in ('SELECT',)}
    expected.update((table, 'INSERT') for table in ('conversations', 'outbox', 'inbox'))
    expected.update((table, 'UPDATE') for table in ('conversations', 'outbox'))
    # Optional V8 extensions remain exact: approval is read-only;
    # continuation provenance is append-only, never mutable.
    resume = {('intake_resumptions', 'SELECT'), ('intake_resumptions', 'INSERT')}
    durable_session = {
        ('v8_session_sessions', 'SELECT'),
        ('v8_session_inbox', 'SELECT'), ('v8_session_inbox', 'INSERT'),
        ('v8_session_outbox', 'SELECT'),
    }
    fresh_intake = {
        ('v8_intake_states', 'SELECT'),
        ('v8_intake_inbox', 'SELECT'), ('v8_intake_inbox', 'INSERT'),
        ('v8_intake_outbox', 'SELECT'),
    }
    intake_audio = {('v8_intake_audio_outbox', 'SELECT')}
    native_receipts = {('v8_session_briefings', 'SELECT'), ('v8_change_receipt_routes', 'SELECT')}
    # Multi-patient first-message mailbox: INSERT only, never SELECT/UPDATE/DELETE for the runtime role.
    multi_unrouted = {('v8_multi_unrouted_inbox', 'INSERT')}
    multi_receipts = {('v8_multi_unrouted_receipts', 'INSERT')}
    optional = ({('medical_approvals', 'SELECT')} | resume | durable_session | fresh_intake | intake_audio
                | native_receipts | multi_unrouted | multi_receipts)
    if (granted - optional != expected
            or granted & resume not in (set(), resume)
            or granted & durable_session not in (set(), durable_session)
            or granted & fresh_intake not in (set(), fresh_intake)
            or granted & fresh_intake and granted & durable_session != durable_session
            or granted & intake_audio and granted & fresh_intake != fresh_intake
            or granted & native_receipts and granted & durable_session != durable_session
            or granted & multi_unrouted and granted & fresh_intake != fresh_intake
            or granted & multi_receipts and not multi_unrouted <= granted):
        return False
    return True


def validate_v6_write_dsn(dsn):
    try:
        if (type(dsn) is not str or not 1 <= len(dsn) <= 8192
                or any(ord(c) < 33 or ord(c) == 127 for c in dsn)):
            raise ValueError()
        p = urlsplit(dsn)
        q = parse_qs(p.query, strict_parsing=True)
        if not (p.scheme in ('postgres', 'postgresql')
                and p.hostname in (HOST, HOST + '.internal')
                and p.port in (None, 5432) and unquote(p.username or '') == ROLE
                and p.password and unquote(p.path) == '/' + DATABASE
                and not p.fragment and set(q) <= {'sslmode', 'require_auth'}
                and q.get('sslmode', ['require']) in
                    (['require'], ['verify-ca'], ['verify-full'])
                and q.get('require_auth', ['scram-sha-256']) == ['scram-sha-256']):
            raise ValueError()
    except Exception:
        raise ValueError('Private V6 WRITE DSN required') from None


def connect_v6_write(dsn):
    validate_v6_write_dsn(dsn)
    from .google_service_scram_pg import connect_service
    tls = parse_qs(urlsplit(dsn).query).get('sslmode', ['require'])[0]
    conn = connect_service(dsn, sslmode=tls, connect_timeout=5, autocommit=False,
        options='-c statement_timeout=5000 -c lock_timeout=2000')
    try:
        with conn.cursor() as cur:
            cur.execute('SELECT current_database(),current_user,session_user, '
                        'rolsuper,rolcreaterole,rolcreatedb,rolbypassrls '
                        'FROM pg_roles WHERE rolname=current_user')
            if cur.fetchone() != (DATABASE, ROLE, ROLE, False, False, False, False):
                raise ValueError()
            cur.execute('SELECT EXISTS(SELECT 1 FROM pg_auth_members '
                        'WHERE member=(SELECT oid FROM pg_roles WHERE rolname=current_user))')
            if cur.fetchone() != (False,):
                raise ValueError()
            cur.execute("SELECT nspname FROM pg_namespace WHERE nspname LIKE 'nexus_%' "
                        "AND nspname NOT IN ('nexus_v6_google_write_oauth_v1',"
                        "'nexus_v6_google_write_policy_v1','nexus_v6_test') "
                        "AND has_schema_privilege(current_user,oid,'USAGE')")
            additional = cur.fetchall()
            if additional:
                if additional != [('nexus_v7_test',)]:
                    raise ValueError()
                cur.execute("SELECT has_schema_privilege(current_user,'nexus_v7_test','CREATE')")
                if cur.fetchone() != (False,):
                    raise ValueError()
                cur.execute("SELECT c.relname, p.name FROM pg_class c "
                            "CROSS JOIN unnest(ARRAY['SELECT','INSERT','UPDATE','DELETE','TRUNCATE',"
                            "'REFERENCES','TRIGGER']) AS p(name) "
                            "WHERE c.relnamespace='nexus_v7_test'::regnamespace "
                            "AND c.relkind IN ('r','p','v','m','f') "
                            "AND has_table_privilege(current_user,c.oid,p.name)")
                if not v7_runtime_grants_allowed(cur.fetchall()):
                    raise ValueError()
            for schema in ('nexus_v6_google_write_oauth_v1', 'nexus_v6_google_write_policy_v1'):
                cur.execute('SELECT pg_get_userbyid(nspowner)<>current_user, '
                            "has_schema_privilege(current_user,oid,'USAGE'), "
                            "has_schema_privilege(current_user,oid,'CREATE') "
                            'FROM pg_namespace WHERE nspname=%s', (schema,))
                if cur.fetchone() != (True, True, False):
                    raise ValueError()
            for table, mutable in (
                    ('nexus_v6_google_write_oauth_v1.intents', True),
                    ('nexus_v6_google_write_oauth_v1.credential_locks', True),
                    ('nexus_v6_google_write_oauth_v1.credentials', True),
                    ('nexus_v6_google_write_policy_v1.policies', False)):
                cur.execute('SELECT pg_get_userbyid(relowner)<>current_user, '
                            "has_table_privilege(current_user,oid,'SELECT'), "
                            "has_table_privilege(current_user,oid,'INSERT'), "
                            "has_table_privilege(current_user,oid,'DELETE'), "
                            "has_table_privilege(current_user,oid,'UPDATE'), "
                            "has_table_privilege(current_user,oid,'TRUNCATE'), "
                            "has_table_privilege(current_user,oid,'REFERENCES'), "
                            "has_table_privilege(current_user,oid,'TRIGGER') "
                            'FROM pg_class WHERE oid=to_regclass(%s)', (table,))
                if cur.fetchone() != (True, True, mutable, mutable, False, False, False, False):
                    raise ValueError()
        conn.rollback()
        return conn
    except Exception:
        try:
            conn.close()
        finally:
            raise ValueError('Private V6 WRITE identity unavailable') from None
