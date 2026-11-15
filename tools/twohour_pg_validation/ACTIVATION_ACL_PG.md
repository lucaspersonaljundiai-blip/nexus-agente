# Final ACL/RLS fixture validation: eight new PostgreSQL cases

**Prepared locally, not executed in a database by the author.** No server/CI,
publication, Render operation, live grant, OAuth or message was performed. Prior
27/15/8/5 suites remain unchanged and are not invoked.

## Exact planned cases (8)
1. Apply six hash-pinned structural DDL files in their specified order, then the
   actual ACL/RLS script through psql. Run signed CANCEL and REMARCAR fixture flows
   as `nexus_pilot_runtime_v1`, with actual column grants and receipt NO UPDATE.
2. Cross-clinic writes denied (including INSERT and zero-row UPDATE); pre-existing
   journal/trinity SELECT grants are retained, but RLS filters rows to the approved clinic. Foreign-clinic direct reads, counts and OR TRUE queries must not reveal rows.
3. Foreign group/run/generation lease INSERT denied; history/fences and confirmations
   scoped to exact clinic/run/group. Actual runtime fence admission/completion succeeds.
4. A real NON-SUPERUSER/NOBYPASSRLS table-owner role sees all fixture groups and
   passes actual private custody checks; runtime cannot read private approval,
   alter fence state, update receipts or truncate receipts.
5. Unsafe preexisting receipt UPDATE, private column SELECT, existing policy,
   changed owner, or runtime BYPASSRLS aborts. Nonzero psql exit AND unchanged
   catalogs/roles are required; no automatic REVOKE/repair of drift.
6. Actual DB-clock preparation boundary: before opens-15minutes lease INSERT denied;
   after boundary but before opens, actual runtime gate operation permitted.
7. Actual gate lease spans run close while private state becomes DRAINING. Runtime
   completion DELETE still succeeds after close; new admission remains denied.
8. Unmodified default ROLLBACK ACL script leaves exact ACL/policy/role catalog intact.

## Fixture contract and provenance
Existing base-table literals and ten preexisting SQL dependencies are reused from
the prior manual fixture; no old test suite executes. All SIX new structural SQL
files are read from their original repo paths and SHA256 verified against the
byte-identical `activation/STRUCTURAL_SQL_MANIFEST.json` before application.
Only review transaction terminators are converted to COMMIT in memory for this
explicitly disposable fixture. Source SQL remains review-only.

`activation/BASELINE_ACL_FIXTURE.json` contains only runtime privilege metadata
from the already obtained read-only catalog snapshot (no DSNs/data/secrets).
For tables/columns present in this focused schema, those baseline table grants
and non-implied column grants are reproduced, including window UPDATE(created_at)
needed for its SHARE lock. Unrelated absent catalog objects are not invented.
No broad target-table DML is granted to make the tests pass. This is a focused
compatible schema/ACL fixture, not a full clone/certification of every live trigger,
role membership, vault or unrelated object in Render.

Admin `agent` bootstraps only the disposable schema and fictitious roles. Six DDLs
and ACL script run as the distinct table owner `fixture_private_owner`, which is
explicitly NOSUPERUSER/NOBYPASSRLS/NOCREATEDB/NOCREATEROLE. Runtime is a separate
NOSUPERUSER/NOBYPASSRLS role. Thus owner RLS bypass is not confused with superuser
bypass. All credentials are fixed public fixture values on127.0.0.1:55449/nexus_test.

## Only target guard substitutions (in memory)
The copied activation SQL is byte-identical to the approved review source. The
fixture changes only these environment/target guard literals, not any policies,
GRANT lists, ownership preimage or effective ACL postimage checks:
- production database name -> `nexus_test`;
- production private owner name -> `fixture_private_owner` (including owner membership guard);
- production expected clinic literal -> `clinic`, matching existing fake signed-ingest fixtures;
- TLS predicate -> exact PostgreSQL version160015 (isolated loopback service).
The independently checked fixed loopback DSN is never supplied by an HTTP/GUC or
arbitrary environment override. Approved run/group are fixed psql variables,
properly quoted by the actual source. For apply tests only, the LAST review
ROLLBACK becomes COMMIT. Failure-branch ROLLBACKs and explicit SQL errors remain.
Both transformed guard modes were validated offline before handoff.

## Future single-job execution, only after authorization
Use exact reviewed commit checkout, manual-only workflow, contents:read, no
secrets/deploy, PostgreSQL service16.15 on loopback55449, standard included-quota
runner and <=10minute timeout. Python3.12; existing pinned worker requirements.
Requires the runner's `psql` client (`run_activation_acl.sh` checks `psql --version`).
The script connects to the service but never launches/stops a database.

```sh
bash tools/twohour_pg_validation/run_activation_acl.sh
```

Acknowledgement is required BEFORE any connection, even unittest/discovery reset.
Database/current_user/session_user/version are checked on the same connection
before reset DDL; owner identity is rechecked before owner setup and psql launch.
Service/runner teardown disposes all fake roles and data. No external DB is used.

## Local evidence and boundaries
Python compilation, bash syntax, clean isolated imports, exact8-case discovery,
six structural hashes and both rendered psql guard modes PASS. Missing acknowledgement
causes zero connections; wrong identity tests perform only SELECT, never DDL.
No PostgreSQL statements have been executed during this preparation. Future SQL
results remain unknown. READ/config/policy/Google transport inherit existing fixture
doubles. Passing this would prove the scoped SQL/RLS fixture only, not live OAuth,
production readiness, secret provisioning, or authorization to apply anything.

Security revision 2026-11-14: the prior broad SELECT behavior and its passing historical receipts do not prove tenant read isolation. Both SQL recipes now use frozen approved-clinic predicates on bookings, operations, applied_events and trinity_test_booking_claim. The previous existing-read test is replaced by a negative read/write tenant test. See docs/evidence/cross-clinic-read-isolation-fix-20261114.json; fresh independent review is required before connected application.
