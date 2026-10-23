# Private approval PostgreSQL suite — PREPARED, NOT EXECUTED

Base de7758f256a9e7de25485005211ce852dd207460; worktree operator_approval_real_pg, branch test/skynet-approval-real-pg-prepared-20261023. Separate reviewed correction 6b184223 requires actual READ COMMITTED at transaction entry. No production/shared host edits. New tests only plus this document after that fix.

## Eleven representative real cases (all NOT executed here)
1. Actual schema/FKs and reviewer/runtime separation: positive promotion, negative runtime authority/mapping access and reviewer candidate mutation/principal access; invalid foreign keys reject.
2. Four concurrent promotions with distinct approval IDs: exactly one mapping/bootstrap, losers rolled back.
3. Promotion paused after INSERTs before COMMIT; revocation actually observed waiting on PG lock; after release it must see and consume newly committed bootstrap. Timeout/deadlock is failure, not evidence of safe revocation.
4. Revocation paused after pending bootstrap mutation before COMMIT; existing commit_login actually waits on lock then rejects; no principal/session. This does not claim to revoke sessions created before revocation.
5. Failure at second/final DB clock after promotion or revocation mutations: durable counts/flags unchanged by rolled-back transaction.
6. Actual observed lock wait while approval still valid, then expiry; specific DB clock rejection required, no INSERT. Lock timeout cannot pass the test.
7. Real commit followed by synthetic lost ACK for both promote/revoke: persisted state inspected, one connection per call, no automatic retry or duplicate.
8. Actual RR/Serializable transaction refused with only SHOW transaction_isolation, before authority reads/writes.

9. Login-first positive control uses the same helper/parameters as case 4 and must create one real principal/session; later revocation leaves already-created account/session active, explicitly validating the API boundary.

10. Loader binds approval ID, challenge, browser and supervisor; positive reconstruction before/after each foreign reference proves denial is not broken SQL/ACL. Revocation subsequently rejects the same valid references. No denial consumes the approval.
11. Loader waits on an actual bootstrap row lock while still valid, then rejects at the specific fresh DB deadline; no lock-timeout false PASS, no mutation or consumption.

Cases 1, 4 and 9 now exercise the loader using a fresh administrative adapter/connection. Case 9 verifies a consumed bootstrap cannot be loaded again. Case 4 revalidates revocation after loading during atomic login consumption. These are extensions of the existing cases, not extra counted tests.

## Safety and exact execution contract
Reuse all existing PR70/71 marker, PG16, Unix socket, lab DB and restricted runtime checks. No TCP, DSN, server startup, installation or environment bypass. Do not run in Render or any persistent database. All ambient PG* variables are forbidden. Setup drops only fixture schemas inside the checked lab and creates temporary NOLOGIN role nexus_candidate_review_test with explicit column privileges; if that role already exists setup refuses instead of adopting/deleting it. Cleanup drops schemas and that fixture-owned role. Runtime is not granted administrative authority. The pending-login case adds the existing synthetic login-table privileges only to the disposable runtime role.

Existing AF_UNIX creation denial in this executor remains a blocker. No socket retry/PG execution was attempted. Use only the separately available authorized disposable laboratory. The prior 16 PG proofs do not cover this new mapping/isolation guard.

On that laboratory only, with its existing LOCAL_SYNTHETIC_ONLY marker and NEXUS_PG_TEST_ROOT pointing at its pg-local-lab directory, set:
- NEXUS_PG_REAL_TESTS=local-synthetic-only
- NEXUS_PG_IDENTIFICATION_TESTS=local-synthetic-identification-only
- NEXUS_PG_CANDIDATE_TESTS=local-synthetic-candidate-intake-only
- NEXUS_PG_APPROVAL_TESTS=local-synthetic-private-approval-only

From nexus_integrado, using that lab's existing Python/psycopg:
`PYTHONPATH=.:tests python -m unittest test_google_operator_approval_pg_real -v`
Require exactly 11 tests PASS, zero skips/failures/errors. Skipped collection is NOT a result. No lifecycle script or paid CI is introduced.

Offline guard command (safe here):
`PYTHONPATH=.:tests ../../operator_session_pr63/.venv/bin/python -m unittest test_google_operator_candidate_approval_pg test_google_operator_approval_pg_real_guard -q`

25 adapter tests + 5 guards are offline only. No real administrator is selected, no live approval/grant exists, and the private reviewer/Android pairing decision remains unanswered. Publication/deploy and real administrative operation remain separate authorization gates.

## Loader extension snapshot
Base a762ad17428077167e2700bec33c1e196fba47d6 (published loader1018f0b),
worktree operator_private_loader_pg, branch test/skynet-private-loader-pg-local-20261023.
Only this document, real suite and offline collection guard changed. Production
loader/host/schema/role grants/cleanup are unchanged. Eleven PG cases PREPARED,
NONE EXECUTED here. Parent reported a separate nine-case laboratory result on
4977955; that older suite does not prove these loader changes. Do not replay prior
laboratory work blindly; when authorized, run the changed suite against this exact
reviewed snapshot. Thirty pertinent offline tests PASS; no skip-based PG claims.
