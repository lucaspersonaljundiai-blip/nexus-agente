# Worker/event contract — isolated proposal for #110

Reference: PR #108 head `a7f6bf40f0fe16dd7b9a7e31b4ec4c79e68b9555`.
The local branch is a **partial byte-for-byte snapshot of `link/`**, not a full
checkout of that commit. Only this document, `worker_contract.py` and
`test_worker_contract.py` are proposed additions. No existing LINK file changes.

## Boundary and integration

The prototype `Task.issue` stays unchanged. At integration, LINK should map it
to a repository-scoped `task_id`, e.g. `github:owner/repo:46`; titles are not IDs.
LINK retains issue discovery, P0 ordering, authorization, atomic claim and retry
policy. This module accepts **events for an already granted lease**, not tasks.
It neither starts workers nor performs external side effects.

`WorkerEvent` requires `task_id`, `agent_id`, globally unique `event_id`,
`lease_until`, `attempt`, `timestamp`, `status`. Times are integer Unix UTC
seconds; `attempt` is a positive monotonically increasing fencing generation,
assigned by the coordinator, not by the worker. IDs are bounded safe strings.

`apply_event(ledger, event, verified_agent_id=..., authorized_task_ids=...,
clock=...)` returns `accepted` or `duplicate`. The transport must independently
verify identity (e.g. validated mTLS or signed token with issuer/audience/expiry),
then map it to an authorized agent and tasks. Never copy these arguments from
the body or an unverified header. No login, keys or credential provisioning are
implemented here. Review by Guardião is still required before integration.

## State and atomicity

- LINK grants `Lease(..., status="claimed")`. `running` starts that generation
  once; `heartbeat` requires running; `succeeded`/`failed` are terminal.
- A heartbeat extends only a live lease, never shortens it, and cannot exceed
  trusted server `now + max_lease_seconds` (default 120). Expiry is inclusive.
- An expired lease can only be replaced by LINK's atomic recovery transaction,
  with `attempt + 1` and a durable audit record. Old owners/generations are
  fenced even when the same agent is reassigned. Terminal retry policy belongs
  to LINK and is not implemented here.
- Event timestamps must be within 30 seconds of trusted server time and cannot
  precede the last accepted timestamp. The clock policy is coordinator-owned; server time is sampled after acquiring
  all receipt/lease reads and their locks, not before waiting on them.
- `Ledger.transaction()` must serialize event processing **with claims and
  recovery**, read the authoritative lease, and commit receipt + lease together.
  The lease read must acquire and retain the same lock used by grant/recovery
  through record and commit. The post-read clock sample is the linearization
  point: expiry is checked there, **not guaranteed until COMMIT**. No competing
  recovery may interleave. An adapter needing validity through commit must
  enforce a stronger database-side deadline separately.
  Roll back both on any failure. Receipts are globally unique by event ID and
  store the canonical envelope digest. Exact retries are duplicates; reuse with
  changed content is a conflict. Authorization is checked even for duplicates.
- Keep receipts and generation history durably for the supported replay horizon;
  do not evict them while an event can be replayed. Adapter must enforce unique
  keys, serialization and durable commits. A Python dict is not sufficient.

This is **not exactly-once task execution**: acceptance is only a ledger change.
A crash between acceptance and an external action is not solved by deduplication.
The future executor needs durable dispatch/outbox, downstream idempotency and
fencing/reconciliation for uncertain side effects. Do not wire `accepted` directly
to an unprotected Google, WhatsApp or other mutation. No such wiring exists here.

ContractError exposes fixed reason codes, not payloads, tokens, titles or patient
data. Clock and ledger exceptions propagate: the transport adapter MUST catch,
translate and sanitize them before responding or logging; never expose their
raw exception messages.
There is no logger or network I/O; production adapter logs should use only safe
codes and approved opaque correlation IDs, not arbitrary transport headers.

## Evidence and limits

Run `python -m unittest discover -s link -v` from the repository root.
The test-only SQLite adapter uses independent connections, serial transactions,
unique IDs and a reopened database. Tests cover competing starts/recovery,
heartbeat versus expiry, stale fencing, exact replay, conflicting replay,
authorization, clock checks, rollback and unchanged prototype P0 selection.
The grant fixture models required coordinator semantics; it does **not** prove
GitHub issue claim atomicity, production durability, real authentication, or
multiple deployed workers. No production adapter has been selected or activated.
The full NEXUS suite is not available in this partial snapshot; no full-suite
PASS is claimed. Engenheiro must review the chosen ledger/claim integration.

No deployment, environment changes, remote database, secrets or new costs.

## Public API and compatibility — response to LINK review

Reviewed against PR #108 `38d17b149117e534d3ff58c801814e019f5fec87`:
its only change since the original reference is `link/INTEGRATION_PLAN.md`.
The discovery/selection Python interfaces are unchanged. Published contract
source is PR #111 `f49a7f184bde0208c727fad4c57dc2762d64bbb3`.

### File interfaces

`worker_contract.py` exports the integration API (all standard library):

| Symbol | Contract |
| --- | --- |
| `ContractError(ValueError)` | Rejection with a fixed safe reason code. Transport must sanitize other exception types. |
| `MAX_EVENT_BYTES = 2048` | Maximum raw encoded envelope size; a parser resource bound, not scheduling policy. |
| `decode_worker_event(raw: bytes) -> WorkerEvent` | Strict UTF-8 JSON decoder: bounded body, exactly seven fields, no duplicate keys or NaN/Infinity constants; delegates domain validation to `WorkerEvent`. Does NOT authenticate. |
| `WorkerEvent(task_id: str, agent_id: str, event_id: str, lease_until: int, attempt: int, timestamp: int, status: str)` | Frozen validated envelope. Status is `running`, `heartbeat`, `succeeded` or `failed`; constructor rejects malformed identifiers, positive-integer fields or status. |
| `WorkerEvent.digest() -> str` | SHA-256 of the canonical JSON envelope; dedup fingerprint, NOT a signature/authenticator. |
| `Lease(task_id: str, agent_id: str, attempt: int, lease_until: int, status: str = "claimed", last_timestamp: int = 0)` | Frozen coordinator-owned snapshot. Status is `claimed`, `running`, `succeeded` or `failed`. Must never be constructed from an untrusted worker-supplied lease. |
| `Transaction.receipt(event_id: str) -> str \| None` | Read globally unique durable event digest. |
| `Transaction.lease(task_id: str) -> Lease \| None` | Read authoritative lease under the grant/recovery lock. |
| `Transaction.record(event: WorkerEvent, lease: Lease) -> None` | Atomically record accepted envelope/receipt and next lease within the same transaction; no external work. |
| `Ledger.transaction() -> ContextManager[Transaction]` | Serialize events with coordinator grants/recovery, commit on success and roll back on failure; obey the lock/linearization requirements above. No production implementation is included. |

Entry point:

```python
apply_event(
    ledger: Ledger,
    event: WorkerEvent,
    *,
    verified_agent_id: str,
    authorized_task_ids: frozenset[str],
    clock: Callable[[], int],
    max_lease_seconds: int = 120,
    max_clock_skew: int = 30,
) -> str
```

It returns `accepted` only after a successful transaction exit, or `duplicate`
for an identical already-recorded envelope after authorization. Neither return
executes or dispatches work. A changed envelope with the same ID is rejected.
Malformed input/policy, unauthorized scope, unknown task, stale owner/generation,
expired lease, terminal state, timestamp skew/order, invalid renewal or illegal
state transition raise `ContractError`. Clock/ledger failures propagate to the
transport for sanitization; they must not be interpreted as permission to retry
an external side effect. Commit uncertainty requires ledger reconciliation.

`test_worker_contract.py` exposes **no supported runtime API**. `SQLiteFixture`,
`SQLiteTransaction` and `WorkerContractTests` are test helpers only, not a ledger
to import into LINK production. Run with unittest discovery as above.
`WORKER_CONTRACT.md` is the integration specification, not an executable module.

### Python versions: evidence versus intended compatibility

- The 24 distinct tests were executed on **Python 3.12.14**.
- Repository workflow `nexus-pr-regression.yml` declares **Python 3.11**. No
  separate LINK version pin was found in the inspected tree.
- These modules use Python 3.10+ syntax/standard-library APIs; intended LINK
  target is 3.11. Static parsing with Python 3.11 grammar passed for both Python
  files. This is **not** execution on 3.11 or proof of runtime compatibility.
- Python 3.11 is unavailable in the current executor; a 3.11 runtime test remains
  an integration gate. No runtime was installed and no redundant suite rerun
  was performed for this documentation update. Existing CI path filters do not
  trigger for `link/**`; no CI pass is claimed for PR #111.

### Requested acceptance scenarios: precise current evidence

All PASS entries below are offline, not deployed-worker integration results.

| LINK scenario | Evidence in the 24-test suite | Remaining gate |
| --- | --- | --- |
| 1. Two workers dispute one task | **Partial PASS:** `test_concurrent_recovery_fixture_has_one_grant` models two agents disputing an expired lease, yielding one grant; `test_distinct_concurrent_start_cannot_start_twice` admits one start for an existing grant. | Initial-claim race is not tested; no production claim API or connected workers exist. LINK must implement/test sole-authority ledger claim. |
| 2. Expiry and fencing token | **PASS at contract/fixture boundary:** `test_expired_recovery_fences_previous_attempt_including_same_agent` records generations 1/2 and rejects stale completion. | Production ledger recovery, durable audit retention and downstream side-effect fencing remain untested. |
| 3. Duplicate event | **PASS at ledger boundary:** `test_simultaneous_duplicate_has_one_acceptance` and `test_durable_duplicate_after_reopen_and_expiry`; one acceptance, exact duplicate on reopen, changed-payload conflict. | No evidence of exactly-once external effects; reopening SQLite is not a deployed-process crash/restart test. |
| 4. Crash between effect and ack | **NOT IMPLEMENTED / NOT TESTED.** `test_partial_record_failure_rolls_back_receipt_and_lease` covers only a local transaction error, not an external effect or lost ack. | Executor/outbox, provider idempotency and reconciliation must be supplied and fault-injected before real effects. |
| 5. Late heartbeat | **PASS at contract boundary:** heartbeat expiry and recovery race tests; `test_blocking_lease_read_cannot_renew_expired_lease` rejects a read delayed from 1099 to 1101 for expiry 1100, writes no receipt. Independently reproduced counterprobe. | No guarantee of lease validity until COMMIT or at downstream effect time; adapter/provider need stronger checks where required. |
| 6. Authentication failure | **Partial PASS:** `test_identity_and_task_authorization_fail_closed` rejects mismatched externally supplied identity and missing task scope. | No real authentication, invalid-signature/token/mTLS tests, or pre-claim authentication gate is implemented. A string comparison is not authentication. |
| 7. P0 priority | **PASS for pure selection:** `test_prototype_priority_unmodified` and original priority test order P0 before P1/lower priorities without modifying LINK policy. | No live scheduler, priority enforcement at claim time, or preemption of an already-running task is tested. |

Fail-safe commissioning: remain disconnected/default-off until LINK supplies a
reviewed authoritative ledger and verified-identity transport, completes missing
scenarios and Python 3.11 execution, and obtains Engenheiro/Guardião review.
Do not substitute the SQLite fixture for that ledger, trust request identity
fields, or dispatch side effects from `accepted`/`duplicate`. These requirements
do not authorize provisioning, deploying or using the pilot WhatsApp database.

### Strict envelope decoder increment

The decoder is independent of transport/claim policy. The current seven-field
schema with three IDs capped at 160 ASCII characters fits well below 2 KiB in
normal JSON; 2048 bytes leaves serialization margin while bounding parser work.
Excess whitespace or verbose escape encodings may exceed that explicit wire
limit and are rejected. Future payload/schema growth requires a reviewed bound.
The transport must enforce a corresponding streaming/request-body limit before
allocating a large body; checking existing bytes does not bound network ingress.

Rejected inputs include missing/extra fields, duplicate keys (including escaped
equivalent keys), invalid UTF-8/JSON, non-object or nested field values,
nonstandard numeric constants and invalid domain scalars (e.g. boolean timestamps).
Malformed JSON/depth errors become fixed `ContractError` codes without payload
content. Reuse `WorkerEvent` validation rather than maintaining a second schema.
Authentication and scope still come exclusively from the verified transport;
successful decoding does not grant permission or change ledger state. Signature
verification, where applicable, must use the original request bytes, not the
canonical digest (which is only a deduplication fingerprint).

Increment evidence: **7 new decoder tests + 18 existing contract tests = 25
distinct focused cases PASS on Python 3.12.14**. The six unchanged prototype tests
were not rerun for this parser-only change; their earlier result remains
historical. No full-suite, Python 3.11 runtime or CI pass is inferred.
