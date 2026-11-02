# LOCAL ONLY — UNKNOWN quarantine and legitimate continuity boundary

## Current artifacts
- `quarantine_plan.py`: pure exact-preimage validation + parameterized CAS UNKNOWN→CLOSED and same-statement audit insertion. Does not grant authority.
- `transactional_adapter.py`: one-shot orchestration, preserved old claim, known commit/readback requirements, cancellation/uncertain commit held; unchanged runtime62 transaction guard.
- `concrete_custody.py`: concrete owner/DB identity/ACL checks, distinct CLOSE authority consumption, exact target locks, source62-backed historical validation and authenticated transport bridge. No CLI/env discovery, OAuth, Google CRUD or process state mutations.
- `historical_snapshot.py`: NEW close-only historical integrity reader using unchanged62 AEAD/identity/custody decoders. Original refresh guards remain untouched. Expired old profile may be audited under fresh distinct CLOSE authority; expired CLOSE is rejected, including expiry during precommit.
- `quarantine_audit_REVIEW_ONLY.sql`: explicit new narrow CLOSE authority, one-shot attempt and append-only audit proposal. Default ROLLBACK, no GRANT, unapplied.
- `CONTINUITY_CONTRACT_NOT_IMPLEMENTED.md`: minimal later CLOSED→distinct authorized context contract, not code or operational approval.

## Validation and honest limits
18 local tests PASS (rerun 22:04 UTC); 11 integral and four minimal opt-in PostgreSQL tests prepared, not yet executed (server not started; postgres/psql/initdb absent in PATH, prior socket restrictions not circumvented). Tests cover concurrency via serialized doubles, rollback, audit failure, lost ACK/cancellation, claim preservation, invalid/mismatched IDs, target/provider state qualification and historical-vs-current temporal authority. The historical SQL reader and real PostgreSQL ACL/trigger/locking semantics have NOT yet been exercised end-to-end. The integral harness uses unchanged runtime62 and pinned successor fixture45b9285; fake provider/archive observations are explicitly synthetic and do not qualify production transport.

Independent reviewer caught and fixes incorporated: phantom INSERT races; cross-process claim semantics; cancellation; foreign connection ownership; precise authority/clinic binding; envelope/history preimages; close deadline at commit; ID reuse before consumption. Final tests are rerun after these changes.

## Exact serialization, not a fictional global exclusion proof
The existing per-clinic/professional occupancy lock is acquired first. Then exact group/credential/policy/principal/config/approval/history target rows are locked NOWAIT. Only the two credential lock-marker tables use bounded SHARE table barriers because an absent row cannot be row-locked and existing enrollment inserts those markers before provider I/O. No all-clinic credential/history table freeze or fabricated 'all administrators excluded' boolean is used. Existing in-flight markers/journals must be absent; original claims remain consumed.

Provider worker suspension and WEB supervisor/gates/CREATE blocking are observed through trusted, configured authenticated Render/backend interfaces. No signature or PKI requirement exists. Observations are bounded to 3 seconds per call, fresh, bound to service/account/code; no retry. WEB need not be suspended. The bridge must be configured inside trusted administrative infrastructure; raw request JSON or copied labels are not authentication.

A deployment-specific trusted transport mapping is still NOT provided here. It must use existing read-only APIs/backend, not invent an endpoint. Particularly, fetch_runtime_state while row locks are held must not use a separate FOR UPDATE gate snapshot that conflicts with its own transaction. This must be proven or moved to a pre-lock process observation plus in-transaction DB checks before execution.

## Historical evidence and authorization
Old private_approvals records authorize refresh, not CLOSE; they are historical binding/claim evidence only. A separate explicit owner-protected CLOSE record must bind action, target tuple, original claim, preimage, candidate code and expiry. This component does not create that approval or fabricate user consent. Closed state preserves generation/owners/expiry and old history, retains CREATE false and no readiness.

The real READ evidence is historical qualified success, not current-envelope/WRITE/availability proof. Stored credentials are separately AEAD/binding/scope validated. Their envelope references/hashes and metadata are compared; valid stored WRITE is not CRUD success. The old cause stays INDETERMINATE_NOT_REPLAYED.

## Remaining before any real operation
1. Configure authenticated trusted transport/archive mappings and validate the new schema/transactions/ACLs in isolated PostgreSQL, then review acceptance.
2. Obtain explicit approval before applying schema/authority and executing closure against NEXUS. No such external changes occurred here.
3. CLOSED still does not enable scheduling. Implement/review the separate continuity contract before preparing a new context; never fabricate RUNNING on the old run to call the existing successor helper. No new arbitrary pilot duration proposed.
