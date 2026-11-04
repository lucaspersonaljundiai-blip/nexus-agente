"""Real privilege checks for candidate f0f7613 on an ephemeral Actions service.

The exact application predicate runs without mocks. This checks effective column
privileges and its clinic guard, not row-level isolation of the LAB database.
"""
import argparse
import json
import os
from pathlib import Path
import sys


ROLE = "nexus_pilot_runtime_v1"
DSN = "postgresql://nexus_fixture:nexus_fixture@127.0.0.1:55449/nexus_fixture"
RELATIONS = {
    "nexus_family_reply_refs": ["clinic_id", "provider_ref", "event_digest"],
    "nexus_family_reply_receipts": ["clinic_id", "provider_ref", "provider_state"],
    "nexus_family_pilot_events": ["clinic_id", "event_digest", "sender_digest",
                                   "reply_text", "reply_payload", "delivery_state"],
    "nexus_family_pilot_contacts": ["clinic_id", "contact_digest",
                                     "consent_confirmed", "role"],
}


def denied(action):
    try:
        action()
    except PermissionError:
        return
    raise AssertionError("Expected application privilege denial")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--source-root", type=Path, required=True)
    args = parser.parse_args()
    if not __debug__:
        raise RuntimeError("Assertions required")
    if os.environ.get("GITHUB_ACTIONS") != "true" or os.environ.get(
            "GITHUB_WORKFLOW") != "NEXUS — candidato PostgreSQL manual":
        raise RuntimeError("Reviewed disposable Actions service required")
    if any(key.startswith("PG") for key in os.environ):
        raise RuntimeError("Ambient PostgreSQL settings forbidden")
    sys.path.insert(0, str(args.source_root.resolve()))
    import psycopg
    from psycopg import sql
    from nexus_adaptacao import family_pilot_receipts as receipts

    def connect():
        return psycopg.connect(DSN, connect_timeout=5,
                              options="-c statement_timeout=5000 -c lock_timeout=2000")

    # Use the already provisioned disposable database after the transaction
    # harness. No DDL source is invented or applied to an external database.
    with connect() as admin:
        assert admin.execute("SELECT current_database(),current_user").fetchone() == (
            "nexus_fixture", "nexus_fixture")
        assert 160000 <= int(admin.execute("SHOW server_version_num").fetchone()[0]) < 170000
        assert admin.execute("SELECT 1 FROM pg_roles WHERE rolname=%s", (ROLE,)).fetchone() is None
        admin.execute(sql.SQL("CREATE ROLE {} NOLOGIN NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE NOINHERIT").format(sql.Identifier(ROLE)))
        admin.execute(sql.SQL("GRANT USAGE ON SCHEMA public TO {}").format(sql.Identifier(ROLE)))
        for relation, columns in RELATIONS.items():
            admin.execute(sql.SQL("GRANT SELECT ({}) ON {} TO {}").format(
                sql.SQL(",").join(map(sql.Identifier, columns)),
                sql.Identifier("public", relation), sql.Identifier(ROLE)))
        for relation in ("nexus_family_reply_refs", "nexus_family_reply_receipts"):
            admin.execute(sql.SQL("GRANT INSERT ({}) ON {} TO {}").format(
                sql.SQL(",").join(map(sql.Identifier, RELATIONS[relation])),
                sql.Identifier("public", relation), sql.Identifier(ROLE)))
        admin.execute(sql.SQL("GRANT UPDATE (delivery_state) ON public.nexus_family_pilot_events TO {}").format(sql.Identifier(ROLE)))

    def check(*, restricted=True, clinic="nexus-piloto"):
        with connect() as conn:
            if restricted:
                conn.execute(sql.SQL("SET SESSION AUTHORIZATION {}").format(sql.Identifier(ROLE)))
                assert conn.execute("SELECT session_user,current_user").fetchone() == (ROLE, ROLE)
                flags = conn.execute("SELECT rolsuper,rolbypassrls,rolcreatedb,rolcreaterole FROM pg_roles WHERE rolname=current_user").fetchone()
                assert flags == (False, False, False, False)
            receipts.require_reply_privileges(conn.cursor(), clinic_id=clinic)

    check()
    denied(lambda: check(restricted=False))
    for clinic in ("foreign-clinic", "", None):
        denied(lambda clinic=clinic: check(clinic=clinic))

    # Remove each required grant independently. A successful baseline alone
    # would miss a predicate accidentally dropping one of its requirements.
    grants = [(table, column, "SELECT")
              for table, columns in RELATIONS.items() for column in columns]
    grants += [(table, column, "INSERT")
               for table in ("nexus_family_reply_refs", "nexus_family_reply_receipts")
               for column in RELATIONS[table]]
    grants.append(("nexus_family_pilot_events", "delivery_state", "UPDATE"))
    for relation, column, privilege in grants:
        with connect() as admin:
            admin.execute(sql.SQL("REVOKE {} ({}) ON {} FROM {}").format(
                sql.SQL(privilege), sql.Identifier(column),
                sql.Identifier("public", relation), sql.Identifier(ROLE)))
        denied(check)
        with connect() as admin:
            admin.execute(sql.SQL("GRANT {} ({}) ON {} TO {}").format(
                sql.SQL(privilege), sql.Identifier(column),
                sql.Identifier("public", relation), sql.Identifier(ROLE)))
        check()

    print(json.dumps({"candidate": "f0f7613adbad0b0ca1e707e0b1566d96f0a37e53",
                      "real_privilege_predicate": "PASS",
                      "restricted_principal": "PASS", "wrong_principal_denied": True,
                      "invalid_clinics_denied": 3, "individual_missing_grants_denied": len(grants),
                      "row_isolation": "NOT_TESTED", "external_provider_calls": 0}))


if __name__ == "__main__":
    main()
