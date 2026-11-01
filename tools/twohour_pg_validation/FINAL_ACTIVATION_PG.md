# Final activation delta — six planned real PostgreSQL cases

LOCAL PREPARATION ONLY. No PostgreSQL server, CI, publication, grant, deployment,
Google/Meta call, or real operator approval was executed by this preparation.
These six cases do not run the prior 27/15/8/5/8/4 suites.

1. Real encrypted synthetic operator session/principal/admin grant, actual UI WSGI
   and config API without any READ token. CSRF rejection, first approval,
   default-ROLLBACK of the proposed ACL, baseline replacement denial, first-only
   replay denial. Three scheduling candidates are preserved.
2. Explicit actual replacement ACL, session/grant revocation negatives, stale
   proposal/CAS, superseding revision/source lineage and immutable old history.
   This case does not repeat the separately tested revoked-head scenario.
3. Actual metadata recovery inside READ ONLY transaction; existing scoped run and
   group from eighteen real catalog policies; metadata-only outcome, rejected
   write and policy-expression drift. No authority is inferred from metadata.
4. Actual complete finite-authority stage and commit: crypto preimages, consent,
   principal/policy/scope/config lineage, real custody/SQL/locks, preserved old
   five-minute history, existing recovered two-hour run, fence with NULL readiness,
   unclaimed private approval. Replay cannot extend the run.
5. Explicit rollback preserves every authority row/history/config (sequence gaps
   are allowed), runtime column-SELECT leak fails custody, wrong scope lineage and
   existing same-group approval reject, database trigger fault at final approval
   INSERT proves rollback of prior policy/scope/window/fence writes.
6. Other-session row lock rejects NOWAIT stage; two real sessions race the full
   stage with exactly one commit; stale packet then rejects without new history.

## Fixture boundaries, not production authorization

Only fixed loopback 127.0.0.1:55449, database nexus_test, PostgreSQL16.15, and
fictional fixture-local-only passwords are accepted. Explicit
NEXUS_ALLOW_DISPOSABLE_PG=fictitious-local-service-only precedes any connection.
Same-connection database/current_user/session_user/version validation precedes
DDL/drop. Admin agent bootstraps roles; tested private owner and dedicated config
approver are NOSUPERUSER/NOBYPASSRLS. The owner temporarily receives CREATEROLE to
execute the exact existing role installer, and loses it before tests. The runtime
is a separate real role. No grants extend beyond this disposable database/roles.

Existing guarded activation fixture builds structural/journal DDL but invokes no
old test cases. Existing four config/scope DDL files are used byte-for-byte, except
production database locator in the role installer. The proposed narrow ACL's
source remains ROLLBACK; only explicit fixture application changes the final
statement to COMMIT. Production database/private owner/TLS identity predicates
are replaced with the exact disposable target/version; policy/ACL SQL remains.

finite_authorities.py/recover.py/policy_pin.json copies are byte-exact reviewed
sources. Only fixture target constants and exact URI validator are substituted;
TargetCursor forwards real SQL and results, changing only database/TLS predicates.
Actual custody, principal, encrypted policy/scope/config validation, journal
checks, CAS, locks, transaction timestamps and database side effects are not
mocked. Source_check still executes; its expected digest is the checked-out
fixture implementation, not a claim that old production pins authorize new code.
The workflow must pin the exact candidate checkout SHA and the manifest verifies
changed UI/helper/DDL source hashes before destructive setup.

The eighteen RLS policy names/roles/commands/custody match the reviewed policy
manifest. Their expression hashes are frozen once from the actual approved SQL
installed with synthetic scope/group, before tested mutation. This proves drift
checking in the fixture, NOT reconciliation of the real production policy pin.
No live group, account, approval, deployment identity, patient or token is used.
The fixed synthetic principal deliberately follows the application's exact pilot
binding profile; identity/session/grant are fixture-provisioned, not Google/OIDC
verified. UI+API authentication/crypto/DB checks are real over that synthetic
session. No provider HTTP endpoint is invoked. Placeholder READ/WRITE credential
ciphertexts in stage cases are never decrypted; config cases delete READ tokens.

## Requirements for a separately authorized future run

Manual-only workflow; permissions contents:read; checkout exact candidate SHA,
persist-credentials:false; ubuntu-24.04 with psql16; one postgres:16.15 service,
loopback mapping55449:5432, database nexus_test/user agent and fake password;
one job timeout-minutes:10; install existing private_maintenance/requirements-worker.txt
plus existing PG validation requirements if not included. No secrets, deployments,
external databases, OAuth, browser login, artifacts containing private evidence,
or old-suite repeats. Execute:

    NEXUS_ALLOW_DISPOSABLE_PG=fictitious-local-service-only \
      bash tools/twohour_pg_validation/run_final_activation.sh

Server startup and Docker teardown belong to that explicitly authorized workflow,
not this script. Clean isolated imports, Python syntax, shell syntax, discovery
of exactly six cases and offline no-ACK/no-connection guards were checked locally.
No six-case PostgreSQL PASS result exists yet. This suite exercises stage directly;
apply_once filesystem/uncertain-ACK protocol retains its separate offline evidence,
not a new PostgreSQL ACK-loss claim in these six cases.
