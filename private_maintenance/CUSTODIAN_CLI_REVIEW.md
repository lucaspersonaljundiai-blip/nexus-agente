# Private finite custodian — local review only

Entrypoint: `python private_maintenance/custodian_cli.py --manifest /private/custodian/manifest.json`.
Default validates metadata using a DB-enforced read-only connection, MVCC SELECTs,
and rollback/close. It does not attest readiness, refresh tokens, claim a fence,
write approvals, create schema/grants, or repair missing configuration.
`READ_ONLY_BINDINGS_VALIDATED_NOT_READY` is deliberately NOT operational readiness:
read-only observation does not prove credential locks absent or process inventory.

Only `--run` calls the existing fully composed finite private loop, with its real
DB approval source, actual gate/drain/owner CAS, token renewers and fail-closed
reconciliation. It runs in the main thread/current process, never as a spawned
worker or automatic service. An interrupted/unknown attempt is not retried.

The manifest directory must belong to the effective user and deny group/other
permissions; manifest must be a regular non-symlink 0600 file. Exact fields:
`run_id`, `custodian_nonce` (stable 64hex approved in DB), `approved_by`,
`code_hash` (current `implementation_digest()`), `deployment_ref`,
`python_executable` (resolved absolute interpreter path).
No secrets, DSN, account binding or validity override belongs in this manifest.
Deployment/code/run/custodian pins are independently matched to protected DB
approval; the manifest does not grant permission. A sibling 0600 flock prevents
concurrent custodians in the same deployment directory and is not unlinked.
Cross-host exclusion depends on the durable DB fence, not this local lock.

Secrets are inherited only from the operator-provisioned private process env,
using existing `common.configuration`/`dependencies`; no .env discovery, secret
argv, browser callback, credential writing bootstrap, HTTP control surface or
raw exceptions/env/token logging. Existing exact private DSN/role/TLS checks,
fixed clinic/operator/calendar binding and all current DB configuration checks
remain mandatory. A readonly parameter was added to custody observers only;
normal mutation checks still require transaction_read_only=off.

This code cannot verify who launched an OS process or provision a secret store,
remote service isolation, SDK/runtime supply-chain custody, approved policies,
private approval rows, PostgreSQL schema/ACLs, or deployment capacity/cost.
Those require separately authorized deployment work. No service or billable
resource is created by this patch. A path/deployment_ref is not a remote process
inventory attestation. No production execution or OAuth exchange was performed.

Tests use fixture-only dependencies/SQL/HTTP doubles. 9 CLI tests plus 46 existing
concrete/fenced test executions pass; 70 legacy linux-full executions pass.
Source changes alter implementation_digest; recompute after ALL runtime/private
edits before preparing any approval. Never reuse the published frozen hash.

## Optional CANCEL/PATCH-aware custody

`--include-changes` explicitly requires the selected v3 schema/projection and
separate cancel/reschedule policy columns. It does not enable either permission.
The private DTO captures both current booleans; CREATE CAS predicates/RETURNING
include them, and only CREATE is SET. Any concurrent flag change prevents restore.
The WRITE custody column list includes both columns only in this mode; default
legacy schema behavior remains unchanged.

Refresh checks and the gate-held pre-resume/readiness verifier reject any clinic
change operation outside applied/conflict/rejected and any booking.pending.
They then run the real v3 occupancy projection for the approved professional,
using its own existing advisory lock before policy/principal row locks, with
existing bounded connection timeouts. Missing/malformed lineage fails closed;
no origin/destination hold or terminal journal is deleted or repaired. The check
is conservative across the clinic; projection scope remains the exact approved
professional. Runtime producers still must participate in the durable gate.

Four focused change-maintenance tests cover independent boolean preservation,
full-row CAS, pending/unknown retention and real projection after an actual fake-
transport remarcação flow; corrupt terminal occupancy digest is rejected. These
are offline fixtures, not a production PostgreSQL or Google verification.

The expanded policy schema itself requires `--include-changes`: exact custody
expects 12 legacy columns or 14 expanded columns (including binding_hash).
Without that option, an expanded table is denied even when both operation flags
are false, before any heartbeat/pause. A fifth focused test executes actual
common.custody SQL handling and the finite loop to assert no attestation occurs.
Final focused aggregate: 60 executions passed; legacy aggregate: 70 passed.
