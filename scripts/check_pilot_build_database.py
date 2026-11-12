"""Read-only build-stage check for the authorized free Google pilot migration."""
import os
import sys

import psycopg

def main():
    try:
        with psycopg.connect(
            os.environ["NEXUS_META_POSTGRES_DSN"],
            sslmode="require",
            connect_timeout=5,
            options="-c default_transaction_read_only=on -c statement_timeout=5000",
        ) as connection:
            row = connection.execute("""
                SELECT current_database() = 'nexus_whatsapp_inbox_teste',
                       has_database_privilege(current_user, current_database(), 'CREATE'),
                       EXISTS (SELECT 1 FROM pg_roles WHERE rolname = current_user AND rolcreaterole),
                       EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'nexus_pilot_runtime_v1'),
                       to_regnamespace('nexus_operator_v1') IS NOT NULL
            """).fetchone()
            connection.rollback()
        print("BUILD_PILOT_CHECK correct_database=%s create_schema=%s create_role=%s runtime_role_exists=%s operator_schema_exists=%s" % row, flush=True)
    except (KeyError, psycopg.Error):
        print("BUILD_PILOT_CHECK connection_unavailable", flush=True)
        return 1
    return 0 if row[0] else 1

if __name__ == "__main__":
    sys.exit(main())
