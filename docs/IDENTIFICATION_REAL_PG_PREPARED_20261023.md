# Identification PG real: prepared, NOT executed

Base ea4ecf3e9fbb233fbd889ea262ebf849b00a1651. Local-only ownership two new test
modules and this document. No shared runner, application or migration changed.
No publication (including issue46), deployment or paid workflow.

Capability inspection19:22UTC: postgres, psql and qemu-system-x86_64 absent from
PATH; no /usr/lib/postgresql, downloaded package root or VM image found in the
available workspace/shared/tmp locations; test venv has no psycopg. No installation,
download, executable VM, host service or database action attempted.

Read source of Trinity PR68 c24cbafbc31e81ce4d887157c9c5c17d4fa697d7 builder/runner
and Morpheus18fdc50333b7057b38736bca6641b73270aeed94 runner/report. Their reported
26/7 PG passes belong to those suites/environments, not this adapter. Builder
requires extracted verified Ubuntu packages. TCG restrict=on loopback forwarding
is a reusable capability, but its nexus_runner is DB owner/NOCREATEROLE, not the
separate least-privilege runtime required for identification ACL proof.

Prepared nine real cases:
1. Row lock succeeds with UPDATE(lock_marker); active/hash/revoked mutations,
   supervisor INSERT and CREATE TABLE fail with InsufficientPrivilege.
2. Four concurrent challenge claims produce one winner.
3. Four callback claims produce one winner.
4. Supervisor deactivation after begin rejects and burns callback.
5. Failure after successful intent INSERT rolls back visibility.
6. Real COMMIT followed by synthetic lost ACK returns failure, no retry; claim
   remains burned and visible from a fresh connection.
7. Foreign browser cannot consume rightful intent.
8. Challenge revocation after begin rejects callback.
9. Actual PG lock wait observed before expiry; post-lock clock barrier rejects,
   with explicit deadline-failure sentinel excluding lock_timeout false PASS.

Six offline guard tests PASS; total387 offline cases PASS, zero skips. The9 real
cases were only compiled/collected by guards; they have NOT run. No PG proof.

Existing Unix lab safety guards reused unchanged: fixed nexus_oauth_lab, local
socket under marked pg-local-lab, PostgreSQL16, restricted nexus_oauth_test_app,
no DSN. New NEXUS_PG_IDENTIFICATION_TESTS exact opt-in plus original lab opt-in
required; any ambient PG* setting is rejected. Setup verifies server/role before
DDL; resets ONLY nexus_identification_v1 in that lab. No Google/Meta transport.

Execution is pending a reviewed disposable environment and authorization for
fixture-only schema/ACL changes. Existing CI authorization has been consumed.
Do not dispatch. A future QEMU integration must create a separate ephemeral app
role at guest bootstrap and preserve admin/runtime separation; it requires an
explicit reviewed connection adapter, not weakening Unix guards or using the DB
owner for both. Importing/collecting tests does not grant execution authorization.

No real credentials, persistent security grants or public listener are needed
for a correctly configured disposable guest. Nevertheless, role creation and
DDL/grants must be confined to authorized disposable fixtures and the VM must be
stopped with port closure verified. No unknown binary should be executed before
package provenance/integrity and source review. RAM storage is not restart or
power-loss durability evidence.
