"""Read-only V6 PostgreSQL readiness probe for a trusted *private* runner.

Does not read patient rows, mutate schema, call Meta/Google, touch V5,
fetch credentials, or open network access. The caller must supply a
transactional connection factory and its expected DB name securely.
A positive result is DATABASE ONLY: never treat it as OAuth/Meta/deploy grant.
"""
from contextlib import closing

REQUIRED_TABLES = ("runs", "bookings", "leases", "offers")
REQUIRED_COLUMNS = {
    "runs": {"run_id", "clinic_id", "calendar_id", "fence_state",
             "relay_enabled", "consent_current", "calendar_exclusive",
             "opens_at", "closes_at", "authority_until"},
    "bookings": {"run_id", "operation_ref", "slot_id", "state",
                 "event_id", "write_attempted_at"},
    "leases": {"run_id", "lease_ref", "state", "released_at"},
    "offers": {"run_id", "offer_ref", "sender_digest", "expires_at",
               "state", "selected_slot", "selection_event_digest",
               "confirmation_event_digest"},
}


def inspect_private_v6_db(connect, *, expected_database):
    """Introspect metadata in a read-only transaction, fail closed.

    Does not run ALTER/DDL/INSERT/UPDATE/DELETE, even for test fixtures.
    Only a private connection to an already selected test DB is accepted.
    """
    result = {
        "db_binding_verified": False,
        "schema_present": False,
        "structure_verified": False,
        "permissions_verified": False,
        "ready_for_review": False,
        "google_oauth_verified": False,
        "meta_delivery_verified": False,
        "v6_deployed": False,
    }
    if (not callable(connect) or type(expected_database) is not str
            or not expected_database or len(expected_database) > 100):
        return result
    try:
        conn = connect()
        with closing(conn):
            if getattr(conn, "autocommit", None) is not False:
                return result
            with conn:
                with closing(conn.cursor()) as cur:
                    # First statement. Every subsequent query stays read only.
                    cur.execute("SET TRANSACTION READ ONLY")
                    cur.execute("SELECT current_database()")
                    row = cur.fetchone()
                    if not row or row[0] != expected_database:
                        return result
                    result["db_binding_verified"] = True
                    cur.execute("SELECT to_regnamespace('nexus_v6_test') IS NOT NULL")
                    row = cur.fetchone()
                    if not row or row[0] is not True:
                        return result
                    result["schema_present"] = True
                    cur.execute("""SELECT table_name, column_name
                        FROM information_schema.columns
                        WHERE table_schema='nexus_v6_test'""")
                    actual = {}
                    for table, column in cur.fetchall():
                        actual.setdefault(table, set()).add(column)
                    if any(not required.issubset(actual.get(table, set()))
                           for table, required in REQUIRED_COLUMNS.items()):
                        return result
                    result["structure_verified"] = True
                    cur.execute("""SELECT
                        has_schema_privilege(current_user, 'nexus_v6_test', 'USAGE'),
                        has_schema_privilege(current_user, 'nexus_v6_test', 'CREATE')""")
                    schema_grants = cur.fetchone()
                    if not schema_grants or schema_grants[0] is not True:
                        return result
                    for table in REQUIRED_TABLES:
                        cur.execute("""SELECT
                            has_table_privilege(current_user, %s, 'SELECT'),
                            has_table_privilege(current_user, %s, 'INSERT'),
                            has_table_privilege(current_user, %s, 'UPDATE')""",
                            tuple(["nexus_v6_test." + table] * 3))
                        grants = cur.fetchone()
                        if not grants or grants != (True, True, True):
                            return result
                    result["permissions_verified"] = True
                    result["ready_for_review"] = True
                    return result
    except Exception:
        # No raw DB errors, DSNs, secrets or role names leave this boundary.
        return result
    return result
