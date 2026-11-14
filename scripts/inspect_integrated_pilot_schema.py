"""Private metadata-only inventory. No application rows, providers or migrations.

Run only on the existing free private test service. A successful inventory is
not operator approval, a valid policy, an enrollment or permission to START.
"""
import json
import os
import sys

SERVICE = 'srv-dbqjc0ec6qcc73fh2mag'
DATABASE = 'nexus_whatsapp_inbox_teste'
RUNTIME_ROLE = 'nexus_pilot_runtime_v1'
RELATIONS = (
    'public.nexus_family_pilot_events',
    'public.nexus_family_pilot_contacts',
    'public.nexus_family_pilot_sessions',
    'public.nexus_family_pilot_bookings',
    'public.nexus_family_pilot_meta_statuses',
    'public.nexus_family_pilot_window',
    'public.nexus_family_cancel_confirmations',
    'public.trinity_test_booking_claim',
    'morpheus_changes_v1.bookings',
    'morpheus_changes_v1.operations',
    'morpheus_changes_v1.applied_events',
    'nexus_operator_pilot_scope_v1.scopes',
    'nexus_approved_service_config_v1.heads',
    'nexus_approved_service_config_v1.revisions',
    'nexus_google_write_policy_v1.policies',
    'nexus_google_write_oauth_v1.credentials',
    'nexus_google_write_oauth_v1.credential_locks',
    'nexus_pilot_refresh_v1.fences',
    'nexus_pilot_refresh_v1.operations',
    'nexus_private_calendar_probe_v1.runs',
)
PRIVILEGES = (
    'schema_usage', 'full_table_select', 'any_column_select',
    'full_table_insert', 'full_table_update', 'full_table_delete',
)
RELATION_SQL = """SELECT
    pg_catalog.has_schema_privilege(%s,n.oid,'USAGE'),
    pg_catalog.has_table_privilege(%s,c.oid,'SELECT'),
    pg_catalog.has_any_column_privilege(%s,c.oid,'SELECT'),
    pg_catalog.has_table_privilege(%s,c.oid,'INSERT'),
    pg_catalog.has_table_privilege(%s,c.oid,'UPDATE'),
    pg_catalog.has_table_privilege(%s,c.oid,'DELETE')
 FROM pg_catalog.pg_class c
 JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
 WHERE n.nspname=%s AND c.relname=%s AND c.relkind IN ('r','p')"""


def inspect(connection, *, expected_user):
    stage = 'read_only_guard'
    result = dict(status='NOT_VERIFIED', database_written=False,
                  provider_called=False, operational_readiness_proven=False)
    try:
        if type(expected_user) is not str or not expected_user:
            raise ValueError()
        with connection.cursor() as cur:
            cur.execute('SHOW transaction_read_only')
            if cur.fetchone() != ('on',):
                raise ValueError()
            stage = 'target_guard'
            cur.execute('SELECT current_database()=%s, current_user=%s',
                        (DATABASE, expected_user))
            if cur.fetchone() != (True, True):
                raise ValueError()
            stage = 'runtime_role_lookup'
            cur.execute('SELECT EXISTS(SELECT 1 FROM pg_catalog.pg_roles WHERE rolname=%s)',
                        (RUNTIME_ROLE,))
            if cur.fetchone() != (True,):
                raise ValueError()
            stage = 'catalog_inventory'
            inventory = {}
            for relation in RELATIONS:
                schema, table = relation.split('.')
                cur.execute(RELATION_SQL, (RUNTIME_ROLE,) * 6 + (schema, table))
                row = cur.fetchone()
                if row is None:
                    inventory[relation] = dict(exists=False)
                else:
                    if (type(row) is not tuple or len(row) != len(PRIVILEGES)
                            or any(type(value) is not bool for value in row)
                            or cur.fetchone() is not None):
                        raise ValueError()
                    inventory[relation] = dict(exists=True, **dict(zip(PRIVILEGES, row)))
            result.update(status='CATALOG_INSPECTED', relations=inventory,
                          application_rows_read=False, bindings_verified=False,
                          policy_validity_verified=False)
    except Exception:
        result['stage'] = stage
    finally:
        try:
            connection.rollback()
        except Exception:
            result = dict(status='NOT_VERIFIED', stage='rollback',
                          database_written=False, provider_called=False,
                          operational_readiness_proven=False)
    return result


def main(*, inspector=inspect):
    result = dict(status='NOT_VERIFIED', stage='inputs', database_written=False,
                  provider_called=False, operational_readiness_proven=False)
    try:
        if (sys.argv[1:] != ['--inspect-existing-test-schema']
                or os.environ.get('RENDER_SERVICE_ID') != SERVICE):
            raise ValueError()
        dsn = os.environ.pop('PILOT_DATABASE_ADMIN_DSN')
        for key in ('PILOT_LOGIN_PASSWORD', 'PILOT_BROWSER_ENCRYPTION_KEY_B64',
                    'PILOT_BROWSER_INDEX_KEY_B64'):
            os.environ.pop(key, None)
        import psycopg
        from psycopg.conninfo import conninfo_to_dict
        config = conninfo_to_dict(dsn)
        if (config.get('dbname') != DATABASE or not config.get('user')
                or not config.get('host') or config.get('service')
                or config.get('hostaddr') or ',' in config['host']):
            raise ValueError()
        with psycopg.connect(dsn, sslmode='require', require_auth='scram-sha-256',
                connect_timeout=5, autocommit=False,
                options='-c default_transaction_read_only=on '
                        '-c search_path=pg_catalog -c statement_timeout=5000 '
                        '-c lock_timeout=1000 -c idle_in_transaction_session_timeout=10000') as con:
            result = inspector(con, expected_user=config['user'])
    except Exception:
        pass
    print('INTEGRATED_PILOT_SCHEMA_INSPECTION ' + json.dumps(result, sort_keys=True), flush=True)
    return 0 if result['status'] in ('CATALOG_INSPECTED','CHANGE_PREREQUISITES_INSPECTED') else 1


if __name__ == '__main__':
    raise SystemExit(main())
