# ChangeStore v2: additive schema candidate

24 October 2026. Implements the column shape proposed in c69f0f0 and cancellation
semantics accepted in 7a84f07. Consumer contract inspected at Skynet493496a.

New review-only SQL file adds 8 booking fields, 19 operation fields and 4 applied
event fields to the SAME existing tables. No parallel journal, grants, triggers,
policy rows or backfill. Nullable all-empty legacy groups remain distinct; partial
v2 evidence is rejected through CHECK(COALESCE(predicate,FALSE)), avoiding SQL's
usual acceptance of UNKNOWN checks. Source/destination buffers, policy references,
digest shape and revision bounds are explicit. Cancellation has no target or
result digest/etag; reschedule requires target evidence. Legacy rows do not become
usable shared occupancy merely because the migration preserves them.

Static verification: extracted the actual hook's _BOOK_COLUMNS/_OP_COLUMNS/
_EVENT_COLUMNS with Python AST and matched every newly required field against
the DDL plus the original ChangeStore schema. Results in
CHANGE_FIELDS_STATIC_CHECK_20261024.json. This checks field-name compatibility,
NOT PostgreSQL syntax, constraints, transactional semantics or runtime behavior.
No SQL parser/server/psycopg is available in this workspace; DDL was NOT executed.
No passing SQL or integration test count is claimed.

The shape constraints deliberately do not authenticate policy/confirmation,
recompute digests, compare foreign row snapshots or serialize occupancy. Runtime
v2 claim/finalization, authoritative projection, ACL and the caller-owned origin
release transaction remain required. Existing v1 ChangeStore is not safe to write
v2 rows: it does not maintain the new evidence. Do not deploy this schema alone,
enable mixed writers, or use it as evidence of operational readiness. Apply only
in a discarded authorized database after review and with writers quiesced; it is
not an idempotent reapply script. Transactional DDL should roll back on error.

Next implementation: typed complete source/target evidence and canonical golden
vectors, then v2 claim/finish gated off and using common lock before row locks,
fresh shared projection and Skynet cursor-only release before COMMIT. Never
promote opaque hashes/fixtures to approval or fabricate missing policy data.

All preexisting source preserved. No SQL, real PG, provider, deployment or env
change. Lab HEAD c2d1646/live dep-dbdvrjss728c738mttm0 at same SHA rechecked.
