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
