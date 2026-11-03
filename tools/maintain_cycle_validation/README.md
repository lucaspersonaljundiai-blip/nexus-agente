# Focal disposable PostgreSQL refresh-cycle validation

Two prepared tests, not previously covered by PR197's141 passes:
1. Actual runtime62 run_once + private claim + PostgreSQL AEAD/CAS/renewers: pause/drain, CREATEfalse, READ renewal, WRITE renewal, verify both, CREATErestore, resume generation2→3 and fresh readiness, real elapsed<60s.
2. Synthetic persisted paused=True immediately after WRITE renewal: both renewal returns/SDK calls required, first failure expected at renew_write post-check, then UNKNOWN/CREATEfalse/no readiness.

The complete Google SDK refresh_grant call is mocked at its boundary. No external OAuth/Google/Render/WEB call. Database/credential decoding/renewal persistence/fence/guards are real in disposable PG16.15. This tests one run_once cycle, not the two-hour run_finite loop, and does not establish the actual historical UNKNOWN cause. No administrative recovery schema or new production code.

Fixture helper pinned45b9285ca5693a2a65d727b47cbaa75520d37753 verifies exact200 runtime62 source map and existing fixture SQL pins before local bootstrap. DSN guards restrict all connections to localhost55449/nexus_test and fictitious roles. Tests default OFF. Local collection before CI:2 skipped, no PG result claimed. Run in its own process because fixture assembly temporarily owns imports.

Future dispatch requires explicit approval and available included GitHub allowance with extra-spend blocked. No deployment, production DB change, worker start, real credential exchange, scheduling or merge is authorized by publishing this fixture.
