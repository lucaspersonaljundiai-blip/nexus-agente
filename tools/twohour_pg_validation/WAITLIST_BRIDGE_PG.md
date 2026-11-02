# Waitlist handoff + confirmation bridge: isolated PostgreSQL delta

LOCAL PREPARATION ONLY. Six cases are designed for PostgreSQL 16.15; they have
not been executed against PostgreSQL during this preparation. No server,
container, installation, socket, CI run, publication or external provider is
launched by this package. Earlier suite results do not establish these cases.

## Scope and execution

The 22-file consolidated product is published at PR189 HEAD
`ca2afd30ee098552ff545849875d93b6a21bd993`; this harness remains LOCAL.
Its base before that product publication was
`93001f7c67d0dfe7d7dfdaca1c58cb5e4107557b`. The separate manifest pins actual
product, DDL, fixture and harness bytes. A separate LOCAL, NOT YET PUBLISHED three-file audit-contract fix overlays CA2:
`family_waitlist_audit_outcome_REVIEW_ONLY.sql` adds only `waitlist_interest`
to the installed 13-value CHECK after owner/exact PostgreSQL16 preimage guards.
Without that approved migration CA2 selection fails the CHECK. Historical SQL
and product code remain unchanged. All three review migrations retain ROLLBACK. Only the explicit disposable fixture
mode substitutes the final COMMIT in memory and supplies the fake owner/clinic/run.

An independently authorized future job may use the existing included-quota
Ubuntu runner, PostgreSQL 16.15 service bound to loopback 55449, fixed
`nexus_test` database and fictitious `agent` credentials. Install the existing
pinned `private_maintenance/requirements-worker.txt`; `psql` must already be
available. Use at most one job with `timeout-minutes: 10`, contents read only,
exact checkout SHA, no repository secrets, artifact publication or deployment.
The workflow is NOT part of this local package or authorized for dispatch here.

Run only after separate authorization, in that disposable environment:

```
NEXUS_ALLOW_DISPOSABLE_PG=fictitious-local-service-only \
  bash tools/twohour_pg_validation/run_waitlist_bridge.sh
```

Acknowledgement precedes reset and fixture entry points. Existing guards validate
exact database, session/current user and server version on the same connection
before destructive DDL. Source hashes are checked before reset, including when
loaded through unittest discovery. No variable permits an alternate DB target.

## Six cases

1. The audit delta default rollback preserves CHECK13/history; explicit commit
   must pass its real pg_get_constraintdef preimage, and repeated application
   must deny. Both ledger rollback paths, explicit fixture commit, real FK,
   uniqueness and immutable identity/history, including DELETE/TRUNCATE denial.
2. Real restricted runtime role, initially absent new grants, exact proposed
   column grants and RLS catalog; foreign clinic/run attempts fail closed.
   The exact-parent BEFORE trigger can reject these attempts before the target
   policy's WITH CHECK: these are not mislabeled policy-only SQLSTATE tests.
3. Real signed-input verifier, ingest, handoff consume, dispatch record, sender,
   renderer, HTTP claim and signed-status correlation followed by acceptance.
4. Bad/old/future input, authority negatives and late transactional failure:
   preview cannot leak queued input or dispatch beyond rollback.
5. Two connections overlap while real selection locks are held. The observer
   requires pg_blocking_pids before releasing the winner; one dispatch and at
   most one fake provider call, not merely two sequential thread outcomes.
6. Actual commit followed by synthetic lost acknowledgement; duplicate input
   reconciles without new dispatch. HTTP timeout leaves UNKNOWN and no resend. A separate bounded subcase uses
   a 12-second real window cap, compares persisted preparation/handoff deadlines,
   waits on database clock and denies late acceptance. Earlier success also
   checks duplicate/repeated acceptance; 300 seconds is a ceiling, not a promise.

## Fixture boundaries (not deployment approval)

The first offer's event/provider correlation/delivered receipt is deliberately
seeded. This cannot prove first proactive offer delivery. Existing CREATE is
historical fixture state, not execution of the CREATE executor. Setup reuses
existing cancellation/ledger fixtures rather than changing product constraints.
A fixture-only, audited AST substitution changes exact `clinic` string literals
to `nexus-piloto` in isolated copies of the old fixtures: the actual sender's
clinic guard remains intact. Production Python and SQL are never transformed.

READ/config/availability authorities are explicit fakes. Real SQL/advisory and
row locks, admission operations, two new ledgers, consume/bridge/sender and
receipt primitives are used. HTTP is intercepted locally, and service connector
is replaced with fixed-target psycopg connections; this does not verify SCRAM,
OAuth, complete WSGI routing, live Meta policy or external delivery.

The proposed new ledger ACLs exist only as comments in source SQL. The helper
implements them explicitly in the disposable fixture, including negatives;
this is not an approved production ACL migration. Setup uses the private fixture owner; new live-turn ingress/status, sender and
admission use the actual restricted runtime role, with no product guard bypass.

Accepted interest is not a booking, hold, reservation or Calendar WRITE. No
claim of operational readiness follows from static tests, nor from a future
isolated pass alone. Publication and execution remain separate decisions.

## Canonical-byte pin correction

Before publication, remote-tree comparison found eight old prerequisite SQL
files whose local copies differed only in trailing LF or CRLF normalization.
Their manifest pins now use exact CA2 repository bytes, without changing any
repository SQL. Local hash agreement alone was insufficient: the final
repo-path/local-path/Git-blob map must also match the candidate remote tree
before moving a ref or dispatching CI. The earlier 7f88 manifest is superseded.
