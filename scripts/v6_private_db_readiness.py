"""Read-only V6 PostgreSQL readiness probe for a trusted *private* runner.

Does not read patient rows, mutate schema, call Meta/Google, touch V5,
fetch credentials, or open network access. The caller must supply a
transactional connection factory and its expected DB name securely.
A positive result is DATABASE ONLY: never treat it as OAuth/Meta/deploy grant.
"""
from contextlib import closing

REQUIRED_TABLES = ("runs", "bookings", "leases", "offers", "outbound_attempts")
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
    "outbound_attempts": {"run_id", "clinic_id", "sender_digest",
                         "offer_ref", "message_ref", "menu_kind",
                         "payload_digest", "state", "provider_digest"},
}
REQUIRED_UNIQUE_INDEXES = {
    "runs_pkey", "v6_one_unclosed_run_per_calendar", "bookings_pkey",
    "bookings_clinic_id_calendar_id_slot_id_key",
    "leases_pkey", "offers_pkey", "v6_one_offer_per_sender",
    "outbound_attempts_pkey", "v6_one_menu_per_offer_kind",
}


def inspect_private_v6_db(connect, *, expected_database):
    """Introspect metadata in a read-only transaction, fail closed.

    Does not run ALTER/DDL/INSERT/UPDATE/DELETE, even for test fixtures.
    Only a private connection to an already selected test DB is accepted.
    The runtime role needs USAGE + SELECT/INSERT/UPDATE only; it must not own
    the schema, CREATE objects, DELETE/TRUNCATE records, or grant PUBLIC access.
    """
    result = {
        "db_binding_verified": False,
        "schema_present": False,
        "structure_verified": False,
        "permissions_verified": False,
        "least_privilege_verified": False,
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
                    cur.execute("SELECT current_database(), current_user, session_user")
                    row = cur.fetchone()
                    # ACL-only checks do not prove direct runtime authentication:
                    # SET ROLE can match current_user while session_user differs.
                    if row != (expected_database, "nexus_v6_runtime",
                               "nexus_v6_runtime"):
                        return result
                    result["db_binding_verified"] = True
                    cur.execute("SELECT to_regnamespace('nexus_v6_test') IS NOT NULL")
                    row = cur.fetchone()
                    if not row or row[0] is not True:
                        return result
                    result["schema_present"] = True
                    # Protected reader must be schema-owned and not public.
                    cur.execute("""SELECT p.prosecdef,
                            p.proowner <> (SELECT oid FROM pg_roles
                                            WHERE rolname=current_user),
                            has_function_privilege(current_user, p.oid, 'EXECUTE'),
                            NOT EXISTS (
                                SELECT 1 FROM aclexplode(
                                  COALESCE(p.proacl, acldefault('f', p.proowner))) a
                                WHERE a.grantee=0)
                        FROM pg_proc p JOIN pg_namespace n
                        ON n.oid=p.pronamespace
                        WHERE n.nspname='nexus_v6_test'
                          AND p.proname='locked_run_state'
                          AND p.pronargs=1""")
                    function_guard = cur.fetchone()
                    if function_guard != (True, True, True, True):
                        return result
                    cur.execute("""SELECT table_name, column_name
                        FROM information_schema.columns
                        WHERE table_schema='nexus_v6_test'""")
                    actual = {}
                    for table, column in cur.fetchall():
                        actual.setdefault(table, set()).add(column)
                    if any(not required.issubset(actual.get(table, set()))
                           for table, required in REQUIRED_COLUMNS.items()):
                        return result
                    cur.execute("""SELECT indexname FROM pg_indexes
                        WHERE schemaname='nexus_v6_test'
                          AND indexdef ILIKE 'CREATE UNIQUE INDEX%'""")
                    indexes = {row[0] for row in cur.fetchall()}
                    if not REQUIRED_UNIQUE_INDEXES.issubset(indexes):
                        return result
                    result["structure_verified"] = True
                    cur.execute("""SELECT
                        has_schema_privilege(current_user, 'nexus_v6_test', 'USAGE'),
                        has_schema_privilege(current_user, 'nexus_v6_test', 'CREATE')""")
                    schema_grants = cur.fetchone()
                    if not schema_grants or schema_grants[0] is not True:
                        return result
                    if schema_grants[1] is not False:
                        return result
                    for table in REQUIRED_TABLES:
                        cur.execute("""SELECT
                            has_table_privilege(current_user, %s, 'SELECT'),
                            has_table_privilege(current_user, %s, 'INSERT'),
                            has_table_privilege(current_user, %s, 'UPDATE'),
                            has_table_privilege(current_user, %s, 'DELETE'),
                            has_table_privilege(current_user, %s, 'TRUNCATE')""",
                            tuple(["nexus_v6_test." + table] * 5))
                        grants = cur.fetchone()
                        expected_grants = ((True, False, False, False, False)
                                           if table == "runs" else
                                           (True, True, True, False, False))
                        if not grants or grants != expected_grants:
                            return result
                    result["permissions_verified"] = True
                    # Inspect the entire schema, including relations hidden
                    # from information_schema under this limited role. No
                    # unexpected table/view/foreign table may be accessible.
                    cur.execute("""SELECT c.relname,
                            has_table_privilege(current_user, c.oid, 'SELECT'),
                            has_table_privilege(current_user, c.oid, 'INSERT'),
                            has_table_privilege(current_user, c.oid, 'UPDATE'),
                            has_table_privilege(current_user, c.oid, 'DELETE'),
                            has_table_privilege(current_user, c.oid, 'TRUNCATE'),
                            has_table_privilege(current_user, c.oid, 'REFERENCES'),
                            has_table_privilege(current_user, c.oid, 'TRIGGER')
                        FROM pg_class c
                        JOIN pg_namespace n ON n.oid=c.relnamespace
                        WHERE n.nspname='nexus_v6_test'
                          AND c.relkind IN ('r','p','v','m','f')""")
                    for name, *grants in cur.fetchall():
                        if name not in REQUIRED_TABLES and any(
                                granted is not False for granted in grants):
                            return result
                    # Future tables must not receive runtime grants from any
                    # creator's default ACL. Check catalog as the runtime role,
                    # not just permissions on tables that exist today.
                    cur.execute("""SELECT EXISTS (
                        SELECT 1
                        FROM pg_default_acl d
                        LEFT JOIN pg_namespace n
                          ON n.oid=d.defaclnamespace
                        CROSS JOIN LATERAL aclexplode(d.defaclacl) a
                        WHERE (d.defaclnamespace=0
                               OR n.nspname='nexus_v6_test')
                          AND d.defaclobjtype='r'
                          AND (a.grantee=0
                               OR a.grantee=(
                                   SELECT oid FROM pg_roles
                                   WHERE rolname=current_user)
                               OR (a.grantee<>0 AND
                                   pg_has_role(
                                     (SELECT oid FROM pg_roles
                                      WHERE rolname=current_user),
                                     a.grantee, 'USAGE')))
                    )""")
                    inherited_default = cur.fetchone()
                    if not inherited_default or inherited_default[0] is not False:
                        return result
                    # Sequences (including hypothetical future serial IDs)
                    # must not accidentally become usable by the runtime.
                    cur.execute("""SELECT
                            has_sequence_privilege(current_user, c.oid, 'USAGE'),
                            has_sequence_privilege(current_user, c.oid, 'SELECT'),
                            has_sequence_privilege(current_user, c.oid, 'UPDATE')
                        FROM pg_class c
                        JOIN pg_namespace n ON n.oid=c.relnamespace
                        WHERE n.nspname='nexus_v6_test' AND c.relkind='S'""")
                    if any(any(flag is not False for flag in grants)
                           for grants in cur.fetchall()):
                        return result
                    # Check ACLs directly for grantee OID 0 (PUBLIC), rather
                    # than relying on a pseudo-role name in has_*_privilege.
                    cur.execute("""SELECT EXISTS (
                        SELECT 1 FROM pg_namespace n
                        CROSS JOIN LATERAL aclexplode(
                          COALESCE(n.nspacl, acldefault('n', n.nspowner))) a
                        WHERE n.nspname='nexus_v6_test' AND a.grantee=0
                    ) OR EXISTS (
                        SELECT 1 FROM pg_class c
                        JOIN pg_namespace n ON n.oid=c.relnamespace
                        CROSS JOIN LATERAL aclexplode(
                          COALESCE(c.relacl, acldefault('r', c.relowner))) a
                        WHERE n.nspname='nexus_v6_test' AND c.relkind='r'
                          AND a.grantee=0
                    )""")
                    public_access = cur.fetchone()
                    if not public_access or public_access[0] is not False:
                        return result
                    result["least_privilege_verified"] = True
                    result["ready_for_review"] = True
                    return result
    except Exception:
        # No raw DB errors, DSNs, secrets or role names leave this boundary.
        return result
    return result
