# Full-flow LOCAL review delta — not published or activated

Applies after published candidate e4f99d14a4b15de677bcd482722fb4eaad7ba689
(and current branch workflow-only HEAD e036a8f60b9ffa0de382ee5db392d1622abf3eb6).
Selected CANCEL/RESCHEDULE source: PR184 3e79d16f278f2849bd544d93af3e4f69b66d36b0.
No briefing/history/billing feature integration.

Implemented: existing signed ingest/HMAC/ephemeral queue -> first-change v3 worker
-> operation-specific current policy -> existing Calendar candidate. Shared fence,
patient/tenant provenance, ETag, current READ after reschedule selection and
origin/destination holds remain. Confirmation binds immutable current run and
expires at min(5 minutes, session, policy, run close). DB run guard is repeated
immediately before DELETE/PATCH after final custody reads. No token TTL extension.

Both web change flags default OFF and require finite shared custody. Private
CLI defaults DB-enforced read-only, requires protected 0600 manifest, actual code
hash/deployment/run approvals, main thread and single local process lock.
Expanded policy schema requires --include-changes; absent opt-in cannot attest
readiness. Maintenance checks change journals + real occupancy projection and
preserves both flags in CAS without enabling them. See private CLI/SQL notes.

Evidence: runtime337 PASS; private60 PASS + legacy70 PASS. Independent reviewer83
PASS overlaps these suites; do not add it. Scripted DB/SQLite/fake Google tests.
Prior GitHub run41246743915 proved27 PostgreSQL16.15 tests for the PRIOR published
2h candidate only, not this new composition. No new CI, OAuth, Meta send or liveDB.

Implementation digest of complete runtime/private source:
98eb6f62206f99cfcc11428ea03bf9fd051d424acb470ff14eaacc04d696291f

Limits: only FIRST change of original CREATEv3 (revision0). Cancel after reschedule
or repeated reschedule unsupported and fail closed. This is not E2E readiness or
zero-pause continuity. Stale queued generation/unknown results require reconciliation.
Two new DDL files end ROLLBACK. Ten prerequisite SQL files already match base2d9;
actual database schema/ACL still need inventory and separately approved application.
No privileged worker/service/cost is provisioned or presumed. Existing expired
policies/tokens are not renewed by this artifact.

Incremental PostgreSQL harness: 15 cases prepared, not executed; static/import-only
and pre-DROP identity guards passed. Reuses PR184 fixtures; does not repeat prior27.

Next: approve publication of THIS additional delta and an isolated PG composition
validation (new cases required), then separately exact deployment/schema/ACL/
private-process/official-refresh approvals and T0/T1/A. No production action follows
merely from code review. Full operational plan remains APPLICATION_PLAN_PENDING_REVIEW.md
in the parent artifact directory.
