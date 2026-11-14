# Minimal repair of the isolated test schema — review only

Observed at 14 November 2026 08:20 BRT: the two Morpheus booking/operation occupancy constraints already match the post-cancel source, while policy columns and CREATE-origin shape match the pre-change source and the confirmations relation is absent. PostgreSQL 18 adds separate NOT NULL catalog records; comparison retains raw hashes and treats only validated/enforced redundant single-column records as a representation difference. All nine relation comparisons match the explicitly observed mixed logical map. This is structural metadata, not proof of active consent, writer state or runtime ACLs.

## Exact proposed change

Use only `nexus_integrado/sql/change_test_schema_delta_REVIEW_ONLY.sql`, derived by `scripts/build_change_schema_delta.py` from the two immutable reviewed source blobs. It creates `public.nexus_family_cancel_confirmations` with the existing sender-scoped FKs and immutable confirmation trigger; adds `cancel_authorized` and `reschedule_authorized` as NOT NULL DEFAULT FALSE; and replaces only the CREATE-origin occupancy constraint. It does not replace the two already-updated Morpheus constraints, grant privileges, modify consent, backfill rows or activate any service.

The published file ends in ROLLBACK. It is not an executable owner authorization or runtime bootstrap. Do not replay the entire historical migration chain on the connected database.

## Validation completed

The exact 19 source blobs were verified. Thirteen structural cases passed in a newly initialized disposable PostgreSQL 16.2 standalone backend, including recreation of the mixed source state, full rollback of the minimal delta, and equality of the resulting nine-table catalog to the full reviewed chain. The disposable cluster was removed. Eleven comparator tests and eight existing read-only guard tests passed. Repeated executions are not summed. No concurrency, network/SCRAM, PostgreSQL 18 runtime ACL or connected data validation is claimed.

## Procedure for a separately approved connected application

1. Use only the existing free private setup service and exact isolated test database. Pin the execution commit and delta digest. Keep public WhatsApp inbound and Agenda services unchanged, auto-deploy off and the static start command intact. Preserve private variables; do not copy provider credentials.
2. Open TLS/SCRAM transaction using the existing private custody path, validate service/database/principal, and require an explicitly approved migration run. Confirm that the integrated supervisor is stopped. No operator or patient identity may be fabricated.
3. Acquire the migration advisory lock and exclusive NOWAIT locks on the existing target policy/origin tables and referenced family-event table; set bounded lock/statement timeouts. Compare the current logical catalog to the observed mixed map under these locks. Any drift or blocked writer stops the application.
4. Execute the exact delta statements in the owner's single transaction, with its review transaction envelope replaced only by the separately approved transaction runner. Do not alter source files to enable runtime DDL. PostgreSQL must validate the new constraints against existing test rows. Failure rolls back the whole transaction.
5. Verify the resulting catalog matches the full source post-reschedule state, the two existing Morpheus constraints stayed unchanged, and the new policy flags remain false. Do not grant runtime access or enable booking/changes as part of this structural correction.
6. Commit only after those checks, then verify the catalog from a separate read-only connection. A lost COMMIT acknowledgement is uncertain: retain the record, do not retry automatically, reconcile read-only.
7. Restore the original build command and original inert commit, wait for LIVE, verify configuration, and record sanitized evidence. No real messages, Calendar event, paid service, production operation or supervisor START is included.

The owner subsequently explicitly approved this exact test-only structural delta. It was committed and verified through a separate read-only connection at 2026-11-14 08:32 BRT, then the private free service was restored. See [execution and cleanup receipts](evidence/change-schema-delta-applied-20261114.json). This approval does not extend to runtime grants, live messages, Calendar operations or supervisor START. The absence of grants and inactive flags means structural repair alone does not establish integrated readiness.
