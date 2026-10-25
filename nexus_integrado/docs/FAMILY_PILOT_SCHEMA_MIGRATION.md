# Family pilot: explicit schema provisioning

Request handling, window phase/configuration, and reply sending no longer
create tables. Importing modules never applies a migration.

## Operator-only maintenance primitive

After separate authorization, stop runtime workers and use a maintenance
connection/role. Within **one transaction**, call
`nexus_adaptacao.family_pilot_migration.install_schema(cur)`; commit only on
success, roll back on every exception. Do not call this from the webhook,
application startup, a patient turn, or the reply sender.

The primitive emits eight `CREATE TABLE IF NOT EXISTS` statements and two
`ADD COLUMN IF NOT EXISTS` statements (session offer snapshot and event reply
payload). The statements are designed to be repeatable; real PostgreSQL
migration/idempotency verification remains pending. Existing incompatible
types/constraints are not repaired or certified.

Prerequisites remain separate: contact-enrollment schema/consents and,
when explicitly enabled, confirmation-capture columns and authorization.
This migration does not grant consent, configure a window, approve TTL,
backfill confirmations, send messages, or touch Calendar. No migration has
been applied to a pilot/live database by this change.

## Runtime contract

After input validation, ingestion checks all required relations/columns with
a read-only `SELECT ... WHERE FALSE` before mutations or duplicate ACK.
Optional confirmation-capture columns are checked only when enabled.
Readiness checks do not read participant rows or mutate schema. PostgreSQL's
normal access-share relation locks last until transaction end. Deployment
DDL must still happen in maintenance, not alongside running workers.

Missing PostgreSQL tables (42P01) or columns (42703) raise
`PilotSchemaUnavailable`, a `RuntimeError`. Ingestion's connection context
rolls back before the error escapes; no authorized success ACK is returned.
Window and receipt cursor primitives preserve the existing caller-owned
transaction contract: roll back on any exception. Other errors propagate
unchanged. The sender verifies ledger columns read-only before claim/commit
and before building a transport.

Checks establish relation/column availability, not types, constraints,
privileges, E2E behavior, or clinical readiness. Do not treat a fake cursor's
commit/rollback flags as actual database evidence.

## Focused offline verification

From repository root:

```sh
PYTHONPATH=nexus_integrado python -m unittest discover \
  -s nexus_integrado/tests -p test_family_pilot_no_runtime_ddl.py -v
```

Nine focused tests include four simultaneous synthetic SQL-double entries
with zero DDL, missing table/column rollback, duplicate fail-closed handling,
invalid-input short circuit, and sender preflight before transport.
These are offline contracts, not PostgreSQL locking/concurrency proof.

Offer TTL, business conversation, confirmation deadlines, C1 Store/runtime/
bridge and transport authorization gates are unchanged.
