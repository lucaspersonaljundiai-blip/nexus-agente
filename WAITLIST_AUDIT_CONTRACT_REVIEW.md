# NXW1 audit contract correction — local review only

Real defect: ingest emits `waitlist_interest`, but the historical Calendar audit migration permits only thirteen other outcomes. A valid NXW1 selection/interest transaction would therefore fail its audit INSERT under PostgreSQL. JOIN/LEAVE use existing outcomes and need no extra value.

This separate migration adds exactly `waitlist_interest`, retaining all thirteen existing outcomes and NOT NULL. It does not change ingest semantics, rewrite history, remove the CHECK, add permissions or alter the frozen CA2 package. The original migration remains unchanged.

Order: historical Calendar audit CHECK13 → this review migration → NXW1 use. Handoff/dispatch migrations remain separately required. The table is locked before checking the approved private owner, current/session principal, named validated CHECK, outcome TEXT/NOT NULL and exact PostgreSQL16 deparsed CHECK13 expression. Missing, altered, already-upgraded or unvalidated constraints abort. No IF EXISTS or retry fallback. Applying requires a separately approved target, owner, quiescence, backup and explicit COMMIT conversion. Default is ROLLBACK.

Adding the new CHECK validates existing rows atomically. Failure rolls back both constraint operations. After a committed upgrade and any waitlist_interest audit, reverting to CHECK13 would fail validation: do not delete or relabel audit to force rollback. Keep the compatible expanded contract when rolling back application code, or obtain a separate reviewed recovery plan. ACCESS EXCLUSIVE lock is bounded by a2s lock timeout/30s statement timeout. No additional ACL is proposed.

Four offline tests passed: original CHECK13 reproduces rejection; CHECK14 accepts only the exact extension while preserving old rows/rejecting unknown and NULL; actual ingest outcome assignments equal the14 allowlist; static guard/order/ROLLBACK checks. SQLite executes extracted CHECK expressions; it does NOT execute PostgreSQL ALTER/locks/catalogue/psql or prove the precise deparser output. The PostgreSQL16 isolated harness must validate that preimage expression before any deployment.

Local execution uses AUDIT_CONTRACT_BASE_ROOT for the canonical historical SQL tree and AUDIT_CONTRACT_PRODUCT_ROOT for the frozen consolidated product tree; normal repository execution defaults both to nexus_integrado. Neither variable authorizes a database connection; tests use only in-memory SQLite and local source files. No PG, provider, CI, publication, deploy or live action.
