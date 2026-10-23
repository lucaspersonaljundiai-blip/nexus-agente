# Candidate intake PostgreSQL — prepared, NOT executed

Published code target:7c2c0c4ec13e054a1112ff2749b6026a83fd5d53.
Local base37a11d5aacae9db9f54c7b6930f04e5046e724ab has identical published
application/test blobs but synthetic partial ancestry. No application or existing
runner/host changed. Only two new tests and this document; no publication.

Seven real cases are prepared: least-privilege INSERT with forbidden SELECT/
UPDATE/DELETE/authority mutations; two challenges of the same supervisor cannot
cross; four concurrent inserts with one winner; current supervisor/challenge
revocation; final failure after successful INSERT rolls back; real commit plus
synthetic lost acknowledgement persists once and is not retried; observed real
lock wait expires candidate before INSERT with deadline-vs-lock-timeout proof.

Tests reuse the existing identification fixtures and marked Unix-only lab gates,
not a new runner/server or fake production store. The fixtures create/drop the
identification schema ONLY in that disposable lab. Candidate table receives
INSERT only; admin fixtures read counts and manipulate revocation. The runtime
role is not schema owner, superuser or an administrative role. All existing
PG16/Unix-listener/database/role checks run before DDL. No ambient PG* allowed.

Additional exact opt-in:
NEXUS_PG_CANDIDATE_TESTS=local-synthetic-candidate-intake-only
Existing required gates remain:
NEXUS_PG_IDENTIFICATION_TESTS=local-synthetic-identification-only
NEXUS_PG_REAL_TESTS=local-synthetic-only
NEXUS_PG_TEST_ROOT=/data/pg-local-lab (guest example, not a host DSN)

## Future authorized PR70 execution

Use PR70 builder/lifecycle0c88ffe with its already trusted package/guest artifacts,
no NIC, private Unix socket55439, restricted nexus_oauth_test_app and clean RAM
lab. Source manifest must include published7c2c0c4 plus these reviewed additions,
with exact Git blobs verified; never substitute the old148-file manifest blindly.
Do not run the old12 tests as evidence for this new table.

In the guest test runner, with guards configured BEFORE importing real modules:

    real = runner.execute_tests(env,
        ('test_google_operator_identification_pg_real',
         'test_google_operator_candidate_pg_real'), 16)

Require16 tests, zero skips/errors/failures and exit0. Nine original identification
cases plus seven new intake cases. Only then claim PG evidence. Existing runner
workflow and its329/12 counts are untouched; no CI dispatch is authorized here.

Prepared checks executed here:
PYTHONPATH=.:tests python -m unittest test_google_operator_candidate_pg_real_guard test_google_operator_candidate_pg test_google_operator_identification_pg_real_guard -q
27 pertinent offline checks PASS (5 new gates +16 intake DBAPI +6 original gates).
This is NOT16 PG tests. Psycopg/server/VM were not installed or started, DDL and
privileges were not applied, and no Google/Render/cloud/billing action occurred.

Real tests do not prove recovery after VM/host power loss. ACK-loss wrapper
commits on PostgreSQL then raises locally; it is not a network outage experiment.
