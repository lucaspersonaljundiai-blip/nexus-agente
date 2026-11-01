# Cancellation after first reschedule — six-case PostgreSQL delta

LOCAL PREPARATION ONLY. Baseline PR189 commit
`0911ed2fffd19cea32f58ec0725ea19202e40131`.
No source files in the five-patch product, PR, or migration are changed.
No PostgreSQL, CI, provider, publication, installation or external write executed.

## Six cases, not previous-suite repetition

1. Actual migration default ROLLBACK then explicit fixture COMMIT. Preserve
   confirmed revision0 row bytes, UNIQUE/FKs and existing RLS policies. Old binary
   two-column ON CONFLICT must raise PostgreSQL42P10 after the new three-column PK;
   attempted rewrite of confirmed revision0 is rejected. Writers must be stopped
   for production migration; old binaries must not run on the new PK. No deletion
   or reset of confirmation history is a rollback strategy.
2. Actual runtime role: missing INSERT(booking_revision) rejects; explicit fixture
   grant of ONLY that column permits revision1 alongside immutable revision0.
   UPDATE(key) remains absent/denied, no table UPDATE, cross-clinic RLS denial.
   This fixture grant is NOT a production ACL execution or authorization.
3. Actual first PATCH then current-revision DELETE integration/worker/finalizer,
   two receipts (booking revisions1 and2), inactive booking and empty projection.
   Old confirmation/button cannot consume new revision; replay never repeats
   DELETE. CREATE journal/origin, first PATCH operation/receipt and confirmation0
   remain byte-identical.
4. Two actual PostgreSQL backend sessions race the same revision1 claim under the
   application's common advisory lock and real CAS. One claim/commit winner and
   one DELETE. Callback instrumentation forwards the real claim function; it
   does not substitute a boolean success. Backend IDs are captured per thread; the winning real claim is held uncommitted until pg_blocking_pids proves the rival is blocked by that exact backend. HTTP remains absent until release.
5. Two fault scenarios within one case: DELETE timeout (unknown) and exception
   after actual notice/outbox staging. Final transaction rollback retains current
   destination hold, claimed pending operation/revision1 and first receipt only.
   Historical evidence survives; retry has no second DELETE.
6. Actual final database commit followed by simulated lost acknowledgement. Durable
   revision2/receipt2 is recoverable through the application's SELECT-only-effect
   recovery path (which takes row locks, not a READ ONLY transaction). No second
   DELETE after recovery or restart-style repeat invocation.

## Honest fixture boundary

**CREATE is seeded, not executed.** Existing
`fullflow_fixture/manual_cancel_pg16.py::Case.seed()` directly inserts applied
CREATE journal/Trinity rows and invokes stage_initial_booking. That is synthetic
historical input, not proof of CREATE provider POST, executor, or authentic human
confirmation. This six-case delta is designed to validate real PostgreSQL PATCH→DELETE
revision2 composition from that input when executed; it has not done so yet and
is NOT full CREATE→PATCH→DELETE E2E or Google/Meta E2E.
No fake success replaces SQL/claim/finalizer/receipt/projection guards.

Provider HTTP, OAuth/policy/READ authority and configuration are inherited explicit
fixture doubles. Signed fake WhatsApp envelopes use the actual ingest/parser
boundary, with exact fixed URI DSN; no Meta requests occur. HTTP fake verifies a
separate SQL connection can observe the committed claim before GET/DELETE.
The source instance is reused only for fixture state; production is unchanged.

Reset reuses the existing activation harness setup, not its test cases. It checks
explicit acknowledgement before connection and exact database/current_user/
session_user/PostgreSQL16.15 on the same connection before destructive DDL.
Target is fixed 127.0.0.1:55449/nexus_test, user agent with fixture-local-only
password; runtime nexus_pilot_runtime_v1 is distinct and NOSUPER/NOBYPASSRLS.
No arbitrary DSN environment override. Source hashes are checked before reset.
Production migration stays default ROLLBACK; only this acknowledged disposable
fixture rewrites the final statement to COMMIT.

## Execution status and future prerequisites

No postgres/psql on PATH in current environment. Only previously compiled PG17.6
exists, not target16.15; its earlier socket EPERM and escalation denial remain.
No new material evidence permits retry. No server startup, installation, bind,
escalation, container pull or remote database connection was attempted.

Local verification: Python/shell syntax, isolated clean-venv imports, Case
construction, exactly six discovered cases, missing-ACK prevents reset, source
hash verification. These are not PostgreSQL PASS evidence.

Future separately authorized environment: existing disposable postgres:16.15,
loopback55449, psql16 for the existing scoped ACL installer, known fixture
credentials; exact candidate SHA checkout, existing requirements-worker.txt and
PG requirements; a manual-only contents:read job capped at10 minutes, no secrets,
provider network, deployment, or previous test suites. Run only:

    NEXUS_ALLOW_DISPOSABLE_PG=fictitious-local-service-only \
      bash tools/twohour_pg_validation/run_receipt_change_v2.sh

Do not execute or publish this proposal without the corresponding authorization.
