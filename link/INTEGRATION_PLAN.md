# LINK + Skynet integration plan (25 Oct 2026)

## Components
- LINK PR #108: read-only GitHub discovery and priority selection.
- Skynet PR #111: proposed worker/event contract (offline candidate; inspect before integration).
- Durable transactional ledger: NOT IMPLEMENTED. Must be the sole authority for atomic task claims.
- Runtime worker processes: NOT CONNECTED.

## Safety architecture
1. Discover GitHub issues, default unclassified to NOT runnable.
2. Validate capability, explicit authorization, priority, and dependencies.
3. Claim via a single durable atomic transaction (unique task ID + fencing generation).
4. Return a lease and authenticated worker identity.
5. Heartbeat must include current fencing generation; expired workers cannot commit.
6. Persist events idempotently; retries and DLQ for failures.
7. Record sanitized evidence in GitHub, never patient information or secrets.
8. Release or retry only after bounded attempts and audited failure states.

## Acceptance scenarios
- Concurrent claims: exactly one active lease per task.
- Expired lease: another worker can claim with a newer generation.
- Stale worker: late heartbeat/ack rejected.
- Duplicate event: no duplicate state transition.
- Crash after external side effect: reconcile using provider idempotency keys; do NOT claim exactly-once.
- Unauthorized agent: rejected before claim.
- P0 pilot takes priority over P1.
- Dry run cannot mutate GitHub or Render.

## Gates
Do not merge or deploy until tests pass in an isolated environment and Engineer/Guardian review. No new resources or costs without approval. Existing WhatsApp test database is reserved for the pilot and must not be reused without explicit isolation approval.

## Current status
Design only. PR #111 reports 24 local passes, not independently reproduced here. No production coordinator, durable ledger, or three real workers proven.
