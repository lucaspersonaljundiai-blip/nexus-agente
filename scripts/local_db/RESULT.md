# Local database installation — 2026-11-05
Target: nexus_pilot_local, PostgreSQL 18.6, owner postgres, runtime nexus_pilot_runtime_v1.
Installed candidate.sql in a single transaction after two successful rollback rehearsals and independent review. No remote SQL originals changed. install.sql intentionally rejects nonempty targets; do not rerun on the installed database.

PASS: official DDL dependencies composed; 25 tables installed; all 25 have ENABLE and FORCE RLS. Fixed clinic nexus-piloto, no runtime-controlled tenant switch. Group leases are scoped through fences. Private authority tables default deny. Runtime has no memberships, owner status, superuser, BYPASSRLS or database/schema CREATE.
PASS: permitted local booking INSERT; foreign clinic SELECT invisible; foreign INSERT rejected; foreign UPDATE of an allowed column affects zero rows; own UPDATE succeeds; duplicate booking rejected; foreign booking unchanged; complete rehearsal rollback leaves zero tables.
PASS: real concurrent PostgreSQL transactions for the same slot: one commit, one uniqueness rejection, exactly one row. Synthetic concurrency row removed after verification. No patient data used.

No provider calls, OAuth/Meta changes, START, deployment or costs. This is structural booking/change/receipt preparation, not supervisor/OAuth readiness or E2E certification. The private pilot.json currently contains no runtime PostgreSQL DSN; live credential-based runtime connectivity was therefore not tested. SQL tests used SET LOCAL ROLE from the maintenance connection, exercising the actual restricted PostgreSQL role and RLS.

Sources: sources.json identifies official module constants and historical validation BASE. structure.sql contains only those structural definitions with outer transaction wrappers removed; candidate.sql adds local guards, ACL and RLS. hashes.json records artifact integrity. tests.sql is synthetic and must run in a rollback transaction.
