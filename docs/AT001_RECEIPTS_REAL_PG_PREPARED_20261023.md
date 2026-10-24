# AT001: three real PostgreSQL cases prepared, NOT executed

Base: local `888a24181ed8cc7f6821d04acaec0c7c3054072c`, reviewed runtime DDL fix;
remote origin of that work is full host `f8a7cf7e8250f894981df99e719a54a8eed94c0b`.
This delta changes only two test files and this document. Application code is unchanged.

The existing disposable `pg-local-lab` contract is reused: marker
`LOCAL_SYNTHETIC_ONLY=nexus-oauth-local-lab-v1`, Unix socket only, port 55439,
PostgreSQL 16, database `nexus_oauth_lab`, existing restricted login
`nexus_oauth_test_app`. No installer/server startup/DSN input/network target.
Ambient PG variables are refused. No role or credential is created.
The administrator fixture creates only the new reserved schema
`nexus_at001_receipts_test`, refuses an existing schema, and drops its own
schema afterward. DDL and schema-scoped grants occur only in this expressly
administrative fixture; never in application execution. This is not an
operational grants prescription. All contact/provider values are fictional.

## Exact three cases
1. Explicit complete migration + contact fixture; runtime role is neither
   schema owner nor CREATE-capable (`has_schema_privilege` and an actual denied
   CREATE). Sender commits its claim, calls only a mocked HTTP transport, and
   records acceptance. Real WSGI HMAC-signed delivered status persists and
   links the receipt. The actual pg_catalog SQL is executed, never substituted.
2. Admin removes receipt table. Sender and signed receipt ingress fail closed,
   no HTTP, no runtime DDL, claim remains queued and table remains absent.
3. Admin changes `provider_state` from TEXT to VARCHAR(16), retaining NOT NULL
   and the PK/CHECK. Both paths fail closed, no HTTP, no runtime DDL, queued
   claim and incompatible type/nullability metadata remain unchanged.
   The original DROP NOT NULL fixture was rejected because this is a PK column;
   this replacement targets the runtime exact-TEXT metadata requirement.

All runtime cursor SQL is observed and forwarded to real PostgreSQL; any
non-SELECT/INSERT/UPDATE statement is rejected by the test observer. It does
not fake database rows, constraints or catalog results. Negative cases require
only SELECTs. An unavailable real PG catalog/ACL fails the positive case rather
than turning into a skipped or mocked success. The host imports under cleared
fixture-only environment so startup-smoke flags cannot run.

## Authorized laboratory command (do not run in this socket-denied executor)
From `nexus_integrado`, with the existing trusted Python/psycopg environment:

```sh
NEXUS_PG_REAL_TESTS=local-synthetic-only \
NEXUS_PG_RECEIPTS_TESTS=local-synthetic-receipts-only \
NEXUS_PG_TEST_ROOT=/absolute/existing/pg-local-lab \
PYTHONPATH=.:tests python -m unittest test_family_receipts_pg_real -v
```

Require exactly **3 PASS, zero skips/errors/failures**, plus cleanup of the
reserved schema. Ordinary discovery skips these cases and is NOT PG evidence.
No real PG was run here: the current executor's AF_UNIX EPERM was already
confirmed; it is not retried or bypassed. The suite needs the separately
available authorized lab; no CI dispatch, Render database or new paid service.

Offline verification: `PYTHONPATH=.:tests python -m unittest
 test_family_receipts_pg_real_guard test_family_receipts_schema_gate -v`.
The three guard tests verify early opt-in/marker refusal, exact case count and
transparent SELECT forwarding/DDL rejection; they do not establish PG SQL or
ACL correctness. Existing 736-test reviewed fix is not reclassified as PG.

## Fixture correction — 2026-10-24

Morpheus reported 2 PASS and 1 fixture ERROR (zero skips) on remote `4fd6a68`
([report](https://github.com/lucaspersonaljundiai-blip/nexus-agente/issues/46#issuecomment-6378596391)).
Case 3 failed during setup, not runtime validation. This test-only correction
also adds an offline exact VARCHAR(16) catalog regression for sender and ingress:
SELECT-only rejection, no HTTP, rollback and zero commits. It is not real-PG
evidence. Re-run all three cases on the corrected SHA in the authorized lab;
no PostgreSQL/socket execution was attempted here and 3/3 remains unproved.
