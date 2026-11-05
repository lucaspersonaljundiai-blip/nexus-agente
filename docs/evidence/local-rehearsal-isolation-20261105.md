# Disposable rehearsal correction — 2026-11-05

Supersedes the cleanup procedure in c1fa426. Issue #79 comment 6661810094 correctly identified that the old clinic-wide administrative DELETE could remove an unrelated concurrent row. No actual data loss is established. Do not use that old script against a persistent database.

The signed journey now creates a fresh `nexus_rehearsal_<128-bit random suffix>` database from template0 and the reviewed official 25-table candidate. The private DSN supplies the existing runtime identity; only the database path changes. Remote hosts, wrong roles/databases, weak TLS/authentication and libpq query overrides are rejected. The original pilot configuration and schema are unchanged. Runtime still authenticates over TLS/SCRAM with no ownership, memberships or BYPASSRLS.

There is no row cleanup. Teardown accepts only the exclusive random name plus the recorded PostgreSQL OID and postgres owner; mismatches fail closed. DROP uses no FORCE, so an unexpected active connection prevents removal. This protects the persistent pilot from the former clinic-wide cleanup race; it is not a security boundary against another local superuser.

Validation executed locally on PostgreSQL 18.6 / Python 3.14.4:

- 12 focused safety tests passed (target/DSN overrides, OID/owner, initialization errors, failure teardown, active connections, changed schema guard).
- Full regression: 3594 tests, zero failures/errors, 91.512 seconds. Previous total 3582; the 12 new tests account for the difference. ResourceWarning diagnostics remain in the suite; no failing tests were suppressed.
- Real PostgreSQL adversarial rehearsal passed: after the nine empty-target checks, a separate authenticated connection inserted an independent synthetic booking for the same clinic in a second disposable database. It survived the journey's teardown unchanged. Both disposable databases were then removed. No SQL was sent to nexus_pilot_local by this acceptance script.
- The signed WSGI journey repeated selection, confirmation within a 300-second offer, one durable booking, replay deduplication, patient delivery receipt, uncertain provider result without retry, and commit visibility before ACK. Meta HTTP alone is simulated. This lane still uses built-in fictional availability: Google event NOT_RUN; professional patient-lane send remains correctly blocked.

Reproduce (local maintenance owner, no real providers): `PYTHONDONTWRITEBYTECODE=1 .venv/bin/python scripts/local_db/validate_rehearsal_isolation.py`. For unit regression use `PYTHONPATH=nexus_integrado:nexus_integrado/tests .venv/bin/python -m unittest test_local_rehearsal_isolation`.

No independent review is claimed. Review is requested in #79/PR #221 before any future persistent/shared-database rehearsal. The corrected routine has no persistent-database mode. Full integrated operational acceptance remains pending; this correction does not change OAuth, Meta, public exposure, START or production.
