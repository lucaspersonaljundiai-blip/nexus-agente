# Future isolated PostgreSQL fullflow delta — PREPARED, NOT EXECUTED

**15 delta cases. Latest run41249773794: 1 PASS, 14 errors at fixture ingestion.**
The URI fixture correction below has not been rerun in PostgreSQL/CI.
No server launch, CI dispatch, publication, deployment, provider call, or new cost.
The prior 27-case suite remains unchanged and is not repeated by this entrypoint.

## Inputs and scope
Adapted the three explicit manual PostgreSQL scripts from repository
`lucaspersonaljundiai-blip/nexus-agente`, PR184 commit
`3e79d16f278f2849bd544d93af3e4f69b66d36b0`:
- `nexus_integrado/tests/manual_cancel_pg16.py`, blob `d7c74ed766069061a5d5ad35e94c04fe7a88dfe4`
- `nexus_integrado/tests/manual_reschedule_pg16.py`, blob `80a7b7b57e68ebc5ed90dd44e7e101e09089c8d6`
- `nexus_integrado/tests/manual_reschedule_concurrency_pg16.py`, blob `c32a224fc794744a45b5a3875b33d21a84d04bd2`

Preserves their real SQL/stages/signed-ingest/HMAC/finalization/outbox/concurrency
checks. Removes standalone main blocks and unneeded alternate-DSN assignment;
fixtures now use existing fixed loopback test_real_pg.DSN. Enables the actual
`run_window_required=True` guard and seeds immutable 7200-second run evidence.
Each case starts from dropped/recreated disposable schemas, not TRUNCATE of
immutable history. No source product file is modified by the harness.

## Exact planned cases (15)
1. DDL: CANCEL/REMARCAR default ROLLBACK before isolated COMMIT; flags default FALSE; deferred sender FK catalog.
2. CANCEL happy: claim before fake HTTP, atomic origin/booking/outbox finalization.
3. CANCEL replay/read-only recovery, immutable confirmation, foreign-sender FK.
4. CANCEL post-outbox rollback retains claim, no second DELETE.
5. REMARCAR happy: READ-after-confirm, destination hold and doctor view.
6. REMARCAR replay/recovery; absent lineage fails closed.
7. REMARCAR post-outbox rollback retains source and destination, no retry.
8. PATCH timeout/unknown retains both holds and no subsequent PATCH.
9. Lost final COMMIT acknowledgement injected AFTER actual commit; read-only recovery.
10. Same reservation concurrent workers: observe pg_blocking_pids; one mutation.
11. Same destination concurrent claims: loser holds source, no HTTP/outbox.
12. Actual DB clock closes run before claim: no HTTP or claim.
13. New immutable run replaces projection: old confirmation denied, no HTTP.
14. Run closes after GET and before DELETE: durable claim retained; no DELETE.
15. Unknown change plus explicit synthetic maintenance UNKNOWN fence: reentry denied, holds retained.

This covers only the FIRST change of CREATE v3. Repeated moves/cancel-after-move
remain outside the supported product contract.

## Migration dependencies
Fixture setup uses 14 SQL files: the 8 base-identical dependencies in
`private_maintenance/SQL_DEPENDENCY_REVIEW.md`, two additional existing files
`family_calendar_availability_v1.sql` (blob `d9f6ce8ae155e63a00ce9fb7373845a517e0d6e0`)
and `family_calendar_audit_outcomes_v1.sql` (blob `d85f15c8ed8f27d572f237bb5b844a6f3f2a23d1`),
the existing two-hour/history and refresh-fence review migrations, and the two
new CANCEL/REMARCAR review migrations. Existing literal base tables/write-policy
schema are extracted as the original manual fixture did. This is an explicit
empty disposable fixture, NOT an operational migration runner or catalog approval.
The two new review migrations are first executed unchanged and their rollback
verified, then committed ONLY by in-memory wrapper conversion in this fixture.

## Future invocation (requires separate authorization)
Use the existing exact-SHA pinned, manual-only PostgreSQL16.15 workflow contract.
After approval, the publisher may point its sole test step to:

```sh
bash tools/twohour_pg_validation/run_fullflow.sh
```

Use pinned `requirements.txt` (psycopg plus the cryptography import chain), loopback55449, fake agent/
nexus_test identity, version160015, timeout10minutes, contents:read, no secrets,
no deploy, no artifact upload, no external DB. Pin the final reviewed code+harness
commit; do not use a branch checkout. No workflow modification/dispatch is part
of this local deliverable. Service disposal remains the job/runner lifecycle's
responsibility. The script itself never starts or stops a server.

## Evidence and boundaries
Python compilation, shell syntax, and import-only discovery of exactly15 cases
passed against the fullflow candidate; import did not connect to any database.
Future pass/fail remains unknown until separately authorized execution.
Acknowledgement is enforced at reset entry BEFORE connection, including unittest
or discovery invocation. The exact database/current_user/session_user/version
check runs on the same connection immediately BEFORE destructive DROP statements.
Offline mocked proof passed: missing acknowledgement caused zero connections;
four identity/version mismatches executed only the identity SELECT, never DROP
or fixture DDL. These are local guard checks, not additional PG cases.

Google HTTP, READ snapshot, protected identity/config/policy and commit-ACK loss
are doubles. The fake CREATE source is seeded, not a live provider booking.
UNKNOWN-fence transition is explicitly driven in the fixture; it does not prove
automatic private maintenance orchestration or journal drain integration.
No production ACL/RLS, OAuth/SCRAM/TLS, full supervisor/WSGI lifecycle, actual
provider effects, live send, or operational readiness claim follows this suite.

## Dependency correction after first CI attempt
Run41249043565 failed before collecting/executing cases: AESGCM imports required
cryptography, absent from the original psycopg-only requirements. Local .test-deps
had masked this missing dependency. Requirements now pin cryptography50.0.2,
cffi2.1.1, pycparser3.12 and typing_extensions4.16.0 from the original recorded
TEST_DEPENDENCIES, retaining psycopg[binary]3.2.10. Packages were obtained from
https://pypi.org/simple. A NEW isolated venv (Python3.12.14, -I, no PYTHONPATH or
.test-deps) imports all15 cases with psycopg.connect prohibited; pip check passes.
Official CPython3.11 Linux wheels for the complete pinned set were also resolved
and downloaded successfully. No local Python3.11 interpreter was available; no
new PostgreSQL execution or CI rerun occurred during this correction. The selected
fixture import graph does not require Google SDK/requests; no OAuth is performed.

## Fixture URI correction after second CI attempt
Run41249773794 installed all dependencies successfully and passed the DDL case.
Fourteen cases stopped at the unchanged input guard: the fixture supplied libpq
key/value DSN where signed-ingest requires postgresql:// or postgres:// URI.
Only the fixture now supplies a fixed URI at that boundary; SQL connectors retain
the original DSN. conninfo_to_dict proves exact equivalence (loopback55449, fake
agent/nexus_test, same timeout/sslmode/options). In a clean isolated Python venv,
actual signed CANCELAR and REMARCAR ingestion pass the original input guards and
reach an injected connection sentinel before any DB I/O. All15 cases still import.
No product guard/schema/seed/authority was changed or bypassed. Downstream cases
remain unvalidated until a separately authorized CI run; no automatic rerun.
