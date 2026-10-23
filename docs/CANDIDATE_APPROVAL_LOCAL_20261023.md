# Private candidate approval — local preparation only

Base 5e45e2b448c9b6892d7e8420049a86ed86fe5015; isolated worktree operator_candidate_approval, branch feat/skynet-candidate-approval-local-20261023. Only new private adapter, its tests, and this document are owned. No host/shared core edits or external reservation. No publication, deployment, credentials, real identities, DDL or PostgreSQL execution.

## Complete narrow contract
`PrivateCandidateApprovalStore(administrative_store=..., clock=...)` reuses the existing PG transaction, index HMAC and purpose/locator-bound AEAD. The separate store connection MUST belong to an authenticated, restricted administrative procedure, never the public runtime. Python construction and an argument are not proof of supervisor authentication. That administrative channel and Android pairing are still missing; this module is NOT an authentication system or public approval API.

`promote(challenge_digest, browser_digest, supervisor_reference, approval=SupervisedFirstAdmin(...))` accepts a human-approved subject/operator/clinic/calendar record. It locks existing supervisor/challenge, reads immutable ciphertext candidate, checks exact challenge/browser/supervisor/subject, current revocation and fresh DB time, rejects extension beyond original candidate/challenge expiry, and inserts bootstrap + unique candidate_approvals mapping in one transaction. Mapping existence is irreversible consumption; never delete or upsert it. A replay fails closed, not a second issuance. Plaintext identity remains inside AEAD, not SQL parameters or errors. Approval returns True only after acknowledged commit and a final clock barrier; it does not create a principal/session or call Google.

Existing `commit_login` consumes that exact bootstrap and creates principal/session atomically. Existing bootstrap semantics authorize Google linkage (`google_link_authorized=True`), not actual Google Calendar consent: the human approval must explicitly cover that scope. No administrator is selected by this patch. One administrator per clinic remains the existing DB uniqueness rule, not a new business expansion.

`revoke_supervisor(supervisor_reference)` locks supervisor, disables it, revokes its challenges, marks associated unconsumed bootstrap rows consumed, and records mapping revocation in one transaction. Repeated explicit revocation is safe, but automatic retries after uncertain commit are forbidden. Login and revocation serialize on bootstrap rows: a login completed first can already have created a session/principal. This method deliberately DOES NOT deactivate existing operators or their sessions. That needs a separate authorized account action. Direct administrator SQL that bypasses this coordinated procedure can bypass propagation; no trigger or impossible guarantee is claimed.

All failures rollback the current transaction. A lost/late acknowledgement can occur AFTER a real commit; report failure/unknown and reconcile mapping+bootstrap using private read-only administration, never reissue a new approval automatically. No reconciliation reader is exposed publicly by this module.

## Migration and least privilege (NOT executed)
SCHEMA_SQL adds only candidate_approvals with challenge PK, unique bootstrap FK, supervisor FK and timestamps. Runtime receives NO additional privilege. It retains candidate INSERT-only access; candidate payloads remain immutable. This adapter reads candidate without FOR UPDATE because the existing supervisor/challenge locks serialize promotions and revocations, and unique mapping is the final replay guard. No candidate UPDATE grant is needed.

A future separate administrative role needs schema USAGE; SELECT on supervisor/challenge/candidate/mapping; UPDATE(active) supervisor and UPDATE(revoked) challenge for existing locking/procedure; INSERT and UPDATE(revoked_at) mapping; INSERT and UPDATE(consumed_at) bootstrap (SELECT on bootstrap for predicates). No ownership, broad/inherited UPDATE, CREATE ROLE, principal/session access or public runtime reuse. Grant exact columns after real PG ACL validation; never execute this documentary outline as blind SQL.

## Evidence and remaining gates
16 focused tests use ScriptDB + real AEAD; no SQL engine, durability, lock ordering or actual concurrency proof. They cover corruption/mismatches, TTL/revocation/replay, simulated unique conflict, each SQL-step failure, post-INSERT time barriers, ambiguous/late commit and wire compatibility with unchanged commit_login including consumed-bootstrap denial. Earlier external 16 PG cases do NOT cover this new adapter/table.

Focused command from nexus_integrado:
`PYTHONPATH=.:tests ../../operator_session_pr63/.venv/bin/python -m unittest test_google_operator_candidate_approval_pg -q`

Remaining before operation: independent code review; real PG transaction/race/ACL proof for this new table; authenticated private reviewer and trusted Android/browser delivery; explicit human administrator/linkage approval; approved migration/config/deploy. This completes only the missing identity-agnostic transaction, not the unanswered security/channel decisions.

## Review correction: actual isolation guard
Both private methods now check `SHOW transaction_isolation` as their first statement inside the actual transaction and accept only `read committed`. RR/Serializable/read-uncommitted/unexpected results are rejected before authority reads or writes, with rollback. This prevents revocation from relying on a stale transaction snapshot after waiting for a promotion. It does not silently modify the administrative connection's isolation policy. Focused suite now has 17 offline tests; no real PG was executed for this correction.
