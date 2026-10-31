# Private worker single-use execution — LOCAL REVIEW, not published or activated

Base: fullflow code023e80ea72c4cf01b9a40002f52fc0bf68d6c6c4 (workflow HEADe04219716c5a41920f805a7ebc5fd097d8a0b22f). Prior15/15PG evidence run41251335883 does NOT validate this additional migration/lifecycle.

## Implemented
`PrivateRuntimeWiring.run(enabled=True)` now claims the exact protected approval
before building/running any gate/refresh loop. Both existing custodian_cli --run
and new custodian_worker --run use this same entry. No optional bypass switch.
Default remains read-only; it neither claims nor refreshes.

Claim uses existing private owner/ACL/code checks, exclusive approval-row lock
before SHARE/capture, current concrete approval/binding/policy checks, exact
(group_id,run_id,custodian_nonce,reference,code_hash,deployment_ref) CAS requiring
both claim fieldsNULL and active finite approval. Execution nonce is random and
distinct from custodian_nonce. Revalidate before commit. Only acknowledged commit
and successful connection cleanup allow entry into finite maintenance. A lost
ACK/exception stops; no readback-to-resume, retry, TTL or reset. Same object cannot
retry even a failed attempt. Committed claims prevent new objects/process restarts
from resuming, including when a prior lost resume ACK left the fence RUNNING.

Operational claim fields are separate from the22-field authorization snapshot;
its equality checks were not loosened. SQL adds both fields and write-once
UPDATE/DELETE protection including group/run/custodian identity; BEFORE TRUNCATE
always denies. Owner can administratively change DDL, so trusted ownership and
catalog checks remain necessary. The migration ends ROLLBACK and issues no grants,
authorities or claims; runtime never applies it.

`custodian_worker.py` installs SIGTERM/SIGINT handlers that raise BaseException,
not an exception swallowed by existing recovery loops. Before/during commit or
provider, interruption cannot return to heartbeat/resume; existing durable claims,
credential markers and fencing survive. Only ordinary connection cleanup runs;
no lock/claim/UNKNOWN/hold is released. On terminal outcome/error/duplicate claim,
worker prints a fixed sanitized status and parks using sleep only: no DB, OAuth,
heartbeat or new run. Signals exit parking. Render serviceLive is NOT READY.

## Build and invocation (proposal only)
Checkout repository root at a new explicitly reviewed immutable SHA containing
this delta; no new source SHA is published yet. Install pinned official PyPI
`private_maintenance/requirements-worker.txt`; source modules are included in
checkout, not installed from a similarly named public package. Probe:
`python -I private_maintenance/check_worker_imports.py --source .`
No env/secret/DB/provider work occurs in this build probe.

After separately approved schema/ACL/private env/manifest provisioning:
`python private_maintenance/custodian_worker.py --manifest <private0600file> --include-changes --run`
Omit --run for metadata-only default. Manifest retains exact6 fields and existing
owner/mode checks; new code digest and deployment_ref require NEW approvals.
Private env is never inherited by Gunicorn; no Render API key/secret required.
Manifest provisioning and instance creation are not performed by this code.

## Evidence and limits
14 new focal tests: CAS then effects; one winner among concurrent fake DBAPI
transactions; duplicate/same-instance/restart denial; lost claim commit ACK→zero
provider; lost resume ACK→no reentry; revoked/hash/deploy mismatches; SIGTERM at
commit and during effect; actual OS SIGTERM caught by worker; default read-only;
terminal sleep/no retry and sanitized errors. Additional existing concrete/CLI/
fenced/changes/SDK tests run in a NEW clean pinned venv without ambient .test-deps.
Final count/log is in the package manifest; overlapping reruns are not additive.

These are fake transactional SQL/transport tests, not PostgreSQL locks/triggers/
ACL proof. Before activation, separately approved realPG tests must verify column
shape, write-once update/delete/truncate behavior, competing connections with
exclusive lock and1winner, lock timeout/rollback, commit-ACK uncertainty and actual
role separation. No real OAuth, live DB, Render mutation, publication or newCI.

At-most-once entry with effects, NOT exactly-once execution or guaranteed2h uptime.
If an attempted claim never persisted, no provider could have occurred before its
acknowledged commit; a future first committed claim cannot repeat a prior provider
call from that attempt. Once persisted, even a crash BEFORE provider consumes the
approval and sacrifices availability until human reconciliation/new approval.
No automated mechanism can prove an unpersisted attempt existed after a crash.

A dedicated worker is still only a proposal. Terminal parking continues resource
billing until an authorized operator suspends it. One worker0.5CPU/512MB at the
reportedUS$7/month prorata; proposed≤3h/US$0.10 budget is NOT a platform hardcap.
Creation, billing, suspension monitoring, exact T0/T1/A, identity/secret injection,
new approvals and Google refresh remain separately authorized gates.

Column-level SELECT is explicitly included in private approval custody checks; table-level SELECT alone is insufficient. The new realPG harness has8cases PREPARED,0executed, including column-only SELECT denial; it runs neither the earlier27 nor15 suites. Clean isolated venv regression total76PASS; independent focal review overlaps that count.
