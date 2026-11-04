#!/usr/bin/env python3
"""LAB-only metadata diagnosis. No row values, secrets, or identities are printed.

Run only in the authorized Render WEB LAB Shell, using its runtime environment.
This does not fix policy, change any database state, or prove Google READ.
"""
import json
import os
import sys

FIELDS = ("db_ok", "role_ok", "table_exists", "select_granted", "schema_usage_granted")
SQL = """
SELECT
 current_database() = 'nexus_whatsapp_test_inbox',
 current_user = 'nexus_pilot_runtime_v1',
 to_regclass('nexus_calendar_policy_v1.policies') IS NOT NULL,
 COALESCE(has_table_privilege(current_user,
   to_regclass('nexus_calendar_policy_v1.policies'), 'SELECT'), FALSE),
 COALESCE(has_schema_privilege(current_user,
   to_regnamespace('nexus_calendar_policy_v1'), 'USAGE'), FALSE)
"""

def sanitized_report(values):
    if len(values) != len(FIELDS):
        raise ValueError("unexpected result shape")
    if any(type(v) is not bool for v in values):
        raise ValueError("non-boolean result")
    return dict(zip(FIELDS, values))


def main():
    # Never print DSN, exceptions, query parameters, patients or bindings.
    dsn = os.environ.get("NEXUS_GOOGLE_ENROLLMENT_POSTGRES_DSN")
    if not dsn:
        print("BLOCKED: runtime_dsn_absent")
        return 1
    try:
        import psycopg
        from psycopg.conninfo import conninfo_to_dict
    except ImportError:
        print("BLOCKED: driver_unavailable")
        return 1
    try:
        if conninfo_to_dict(dsn).get("user") != "nexus_pilot_runtime_v1":
            print("BLOCKED: runtime_principal_mismatch")
            return 1
    except Exception:
        print("BLOCKED: invalid_runtime_dsn")
        return 1
    try:
        with psycopg.connect(
            dsn, sslmode="require", connect_timeout=5,
            options="-c default_transaction_read_only=on -c statement_timeout=5000 -c lock_timeout=2000",
        ) as conn:
            with conn.cursor() as cur:
                cur.execute("SET TRANSACTION READ ONLY")
                cur.execute(SQL)
                row = cur.fetchone()
                if row is None:
                    raise ValueError("empty")
                report = sanitized_report(row)
        print(json.dumps(report, sort_keys=True))
        return 0 if all(report.values()) else 2
    except Exception:
        print("BLOCKED: private_read_failed")
        return 1


if __name__ == "__main__":
    sys.exit(main())
