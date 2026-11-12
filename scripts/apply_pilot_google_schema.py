"""Apply the explicitly authorized initial pilot DDL using a private build connection."""
import os
import sys
from pathlib import Path
import psycopg

try:
    with psycopg.connect(os.environ["NEXUS_META_POSTGRES_DSN"],
                         sslmode="require", connect_timeout=5, autocommit=True,
                         options="-c statement_timeout=30000 -c lock_timeout=5000") as connection:
        row = connection.execute("""
            SELECT current_database() = 'nexus_whatsapp_inbox_teste',
                   to_regnamespace('nexus_operator_v1') IS NULL,
                   to_regnamespace('nexus_identification_v1') IS NULL,
                   to_regnamespace('nexus_oauth_v1') IS NULL,
                   NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='nexus_pilot_runtime_v1')
        """).fetchone()
        if not all(row):
            print("PILOT_MIGRATION unexpected_state", flush=True)
            sys.exit(1)
        connection.execute(Path(__file__).with_name("pilot_google_schema.sql").read_text(), prepare=False)
        result = connection.execute("""
            SELECT count(*)=14 FROM pg_tables
            WHERE schemaname IN ('nexus_operator_v1','nexus_identification_v1','nexus_oauth_v1')
        """).fetchone()
        print("PILOT_MIGRATION schemas_applied=%s runtime_login_pending=True" % result[0], flush=True)
        if not result[0]:
            sys.exit(1)
except (KeyError, psycopg.Error):
    print("PILOT_MIGRATION failed", flush=True)
    sys.exit(1)
