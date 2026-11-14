"""Test-only catalog readiness for integrated personal WhatsApp; no provisioning."""
import json
import os

TABLES = (
    'public.nexus_family_pilot_contacts',
    'public.nexus_family_pilot_sessions',
    'public.nexus_family_pilot_bookings',
    'public.nexus_family_pilot_events',
    'public.nexus_family_pilot_window',
    'public.nexus_family_pilot_window_history',
    'public.nexus_family_calendar_writes',
    'public.nexus_family_cancel_confirmations',
    'nexus_operator_pilot_scope_v1.scopes',
    'nexus_approved_service_config_v1.heads',
    'nexus_approved_service_config_v1.revisions',
    'nexus_google_service_delegation_v1.delegations',
)
SERVICE = 'srv-dbqjc0ec6qcc73fh2mag'

def main():
    try:
        if os.environ.get('RENDER_SERVICE_ID') != SERVICE:
            raise ValueError()
        import psycopg
        dsn = os.environ.pop('PILOT_DATABASE_ADMIN_DSN')
        with psycopg.connect(dsn, sslmode='require', require_auth='scram-sha-256',
                connect_timeout=5, autocommit=False,
                options='-c default_transaction_read_only=on -c statement_timeout=5000') as con:
            with con.cursor() as cur:
                cur.execute('SET TRANSACTION READ ONLY')
                cur.execute("SELECT current_database()='nexus_whatsapp_inbox_teste',"
                            "current_user='nexus_inbox_teste'")
                if cur.fetchone() != (True, True):
                    raise ValueError()
                present = {}
                for table in TABLES:
                    cur.execute('SELECT to_regclass(%s) IS NOT NULL', (table,))
                    present[table] = cur.fetchone() == (True,)
                result = dict(outcome='INTEGRATED_CATALOG_VERIFIED', tables=present,
                    database_written=False, provider_called=False,
                    schema_presence_is_not_operational_readiness=True)
            con.rollback()
    except Exception:
        result = dict(outcome='NOT_VERIFIED', database_written=False, provider_called=False)
    print('INTEGRATED_PERSONAL_PILOT_INSPECTION ' + json.dumps(result, sort_keys=True), flush=True)
    return 0 if result['outcome']=='INTEGRATED_CATALOG_VERIFIED' else 1

if __name__=='__main__':
    raise SystemExit(main())
