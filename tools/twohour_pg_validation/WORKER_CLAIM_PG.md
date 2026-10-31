# Worker single-execution PostgreSQL delta: 8 new cases

Prepared locally; **0 new PG tests/CI runs executed by the harness author**. The
prior 27-case and 15-case suites are unchanged and are not invoked here.

## Exact planned scope
1. Review DDL rolls back by default; claim fields must be both NULL or valid pair.
2. Known claim COMMIT precedes fake effects; same-object and fresh-object restart denied.
3. Two distinct real PostgreSQL sessions concurrently claim: exactly one winner.
4. Lost COMMIT ACK injected after real COMMIT: durable claim, zero effects, restart denied.
5. Pre-COMMIT injected failure: complete rollback, zero effects, same object denied.
6. Consumed nonce/time/key immutable; clear/change, DELETE and TRUNCATE rejected.
7. Runtime has no claim SELECT/UPDATE/TRUNCATE; column-only SELECT grant is detected
   by actual custody checks and blocks execution (table SELECT remains false).
8. Revoked approval, code hash mismatch or deployment mismatch cannot consume claim.

## What is real and what is fake
Actual product `PrivateRuntimeWiring._claim_execution`, `_approval`, `_custody`,
`_capture`, `run`, transaction guard and the reviewed SQL execute unchanged.
Approval fixture rows and runtime role are fictitious and exist only in the
explicitly disposable PostgreSQL16.15 service. `_SnapshotReader._capture_cursor`
is stubbed with the existing encrypted-credential fixture snapshot. `_capture`
still performs real approval SQL and policy/scope/ref/time checks. `run_finite`
is replaced by an effect-counting fake: no Google, Render, OAuth or live writes.
Commit loss is injected around a real connection, not by a SQL emulator.
Restart is a NEW wiring object/new SQL connections, not a real Render restart.
The source snapshot helper comes from existing `test_concrete_wiring.py` and its
existing private fixture dependencies; no new framework or remote dependency.

## Safe invocation contract
Keep the approved exact-SHA checkout, manual-only existing workflow, `contents:
read`, no secrets/deployment, PostgreSQL service `postgres:16.15`, loopback mapping
`127.0.0.1:55449:5432`, fake user `agent`, DB `nexus_test`, password
`fixture-local-only`, single job <=10minutes. Install the candidate's pinned
`private_maintenance/requirements-worker.txt` (Python3.12 clean environment).
Only after separately approved publication/CI, run:

```sh
bash tools/twohour_pg_validation/run_worker_claim.sh
```

No new URI ingest route is used: all connections use the same fixed libpq target.
No arbitrary DSN or DATABASE_URL is accepted. Reset checks acknowledgement before
connecting and database/current_user/session_user/version160015 on the SAME
connection before DROP/DDL. Only disposable `nexus_pilot_refresh_v1` schema and
fictitious runtime role are touched. Review SQL wrappers are committed in memory
only for this fixture; repository SQL stays ROLLBACK. Job teardown disposes the
service; this script never launches/stops a server or any persistent daemon.

## Current local checks
Python compilation, bash syntax, clean isolated worker virtualenv imports,
constructor/snapshot compatibility and exactly8-case discovery PASS. Offline
mocked guard proof: absent acknowledgement opens zero connections; four identity/
version mismatches perform only the identity SELECT, never DROP/DDL. No PostgreSQL
server/query was executed during these local checks. Future SQL results remain
unknown. Production ACL/RLS, secret custody, actual refresh/provider correctness,
process signal handling and hosted restart lifecycle are NOT proved by this suite.
