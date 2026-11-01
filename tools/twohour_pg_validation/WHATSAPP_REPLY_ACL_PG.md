# Restricted WhatsApp reply persistence — four planned PostgreSQL cases

LOCAL PREPARATION ONLY: **0 new database/CI runs, 0 external HTTP, no publication
or deployment**. Existing27/15/8/5 suites are not invoked. This harness uses the
actual final sender/preflight/receipt modules, not a rewritten SQL emulator.

## Exactly four cases
1. Baseline missing the three refs INSERT column privileges denies the actual
   sender before claim or HTTP. Running the review SQL unchanged with ROLLBACK
   leaves ACL/RLS catalog identical, and sending still denies with event queued.
2. Commit the actual ACL SQL inside the disposable fixture. Actual restricted
   sender commits attempted state before one fake accepted HTTP response, binds
   hashed correlation, and persists accepted. An actual signed-envelope verifier
   and pilot status parser precede the real receipt primitive under runtime;
   delivered evidence correlates and replay cannot send again. This is not the
   full production webhook dispatcher or actual device delivery.
3. RLS rejects own queued/non-attempted event and an attempted foreign-clinic
   correlation. Runtime has only INSERT on exactly3 refs columns, no table-wide
   INSERT/UPDATE/DELETE/TRUNCATE. A separately seeded foreign QUEUED event is denied
   by the actual sender before claim/HTTP (not merely because it was already sent).
4. Revoking one required INSERT column causes preflight denial before claim/HTTP.
   Restore only that already-reviewed fixture column, then two real sessions race:
   exactly one fake HTTP attempt times out, event becomes unknown, loser/replay
   deny and unknown history remains. No repeated provider attempt or refs rewrite.

## Actual versus fake
PostgreSQL roles/privileges/RLS, joins and lock aliases, sender claim/commit,
correlation INSERT, status receipt INSERT and transactions are actual product
operations. Only protected connection acquisition is redirected to the fixed
local runtime connection and urllib opener is replaced with a counted fake.
The real product guards are never patched. No real Meta/Google/Render request is
made; provider response and timeout are injected. The test's fake HTTP checks a
separate database connection sees the committed attempted state before responding.

The CLI builds only existing contacts/events/refs/receipts tables from current
source definitions. Existing baseline ACL metadata is reused from
`activation/BASELINE_ACL_FIXTURE.json` already published with the previous scoped
ACL harness. No new broad grants are added to satisfy a failing sender.
A distinct NON-SUPERUSER/NOBYPASSRLS owner installs DDL/ACL; runtime is the actual
role name `nexus_pilot_runtime_v1`. Data, token, key, consent, sender and provider
IDs are all fake. There is no live credential discovery.

## Review SQL and fixed target boundary
`activation/REPLY_REFS_ACL_REVIEW_ONLY.sql` is a byte-identical copy of the review
source. It remains ROLLBACK on disk. Only in the disposable fixture, replace the
production database/user/TLS guard with nexus_test/fixture_private_owner and exact
server version160015. Clinic stays the literal `nexus-piloto` in BOTH product and
SQL: no clinic substitution or tenant guard relaxation. For apply cases only,
the final ROLLBACK becomes COMMIT in memory; all source pre/post-image guards,
column lists, RLS expressions and failures stay unchanged.

Acknowledgement and fixed database/current_user/session_user/version checks are
reused before destructive DDL, on that same connection. Owner target checks are
repeated before owner DDL/ACL. URI/libpq fake targets were compared offline for
exact equivalence. All DB connections target127.0.0.1:55449/nexus_test only.

## Future invocation requires separate approval
One manual-only exact-SHA job, PostgreSQL16.15 disposable service, Python3.12 with
current pinned worker dependencies, contents:read, <=10minutes, no secrets/deploy:

```sh
bash tools/twohour_pg_validation/run_whatsapp_reply_acl.sh
```

No psql binary or extra package is needed: this review SQL has no meta commands
and executes through psycopg. The script never starts a DB; job teardown removes
fake roles/data/service. No approval to invoke CI or apply live SQL is implied.

## Preparation evidence
Compilation/shell syntax, clean isolated imports of the latest product files,
exact4-case discovery, source hashes, target-only SQL rendering in both modes,
missing-ack zero-connection check, and actual sender configuration to a pre-DB
sentinel PASS. No actual PostgreSQL or HTTP operation was executed locally.
Future database outcomes, live provider validity and operational readiness remain
unproved. Operator-host pre-construction behavior remains separate offline evidence.
