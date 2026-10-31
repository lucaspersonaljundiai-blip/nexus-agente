# Fullflow SQL dependency audit — no SQL executed

Compared GitHub `fetch_file` / recursive tree blob metadata at PR184
`3e79d16f278f2849bd544d93af3e4f69b66d36b0` against the saved recursive tree of
runtime `2d9c983b7db11b8b3b546bef1964d0343cb2b510`.
**All ten prerequisites are identical blobs, not remote code deltas.** Exact
paths/hashes: `sql-prerequisite-provenance.json`. Initial materialized files had
an extra trailing newline; Morpheus also had CRLF normalized to LF. Local text
hashes must not be mistaken for upstream changes. No prerequisite was added as
a replacement/new patch file. Restore original files from the pinned repository
checkout when assembling a complete isolated migration test environment.

## Dependency order (catalog plan, not authorization to apply)

First verify existing family base tables (sessions/bookings/events), existing
WRITE policy schema/revision trigger, and owner/ACL configuration. These are
existing prerequisites, not provided by the two new migrations. Do NOT run
runtime bootstrap or blindly replay migrations against an existing database.
For a separately authorized **empty isolated** target, dependencies are:

1. `sql/trinity_test_booking_claim.sql`
2. `nexus_integrado/sql/trinity_test_booking_claim_confirmed_v2.sql`
3. `nexus_integrado/sql/trinity_test_booking_claim_origin_release_v1.sql`
4. `nexus_integrado/sql/pilot_shared_create_occupancy_v3.sql`
5. `nexus_integrado/sql/morpheus_changes_base_extracted.sql`
6. `nexus_integrado/sql/morpheus_changes_occupancy_v2.sql`
7. Existing family base -> `nexus_integrado/sql/family_confirmation_provenance_v1.sql`
8. `nexus_integrado/sql/family_calendar_write_v1.sql`
9. NEW `nexus_integrado/sql/family_cancel_integration_v3.sql`
10. NEW `nexus_integrado/sql/family_reschedule_integration_v3.sql`

The CREATE, Morpheus and family-provenance branches are independent until step9;
the above is one valid total ordering. Already-applied identical steps must be
verified in catalog, not applied twice. The two NEW local files now terminate
**ROLLBACK**, not COMMIT. A separately approved migration plan must decide and
review any commit; changing the review wrapper is not runtime authorization.
Some historical prerequisite files lack transaction wrappers or end COMMIT;
this inventory is NOT a safe concatenated execution script.

## Required read-only catalog/evidence checks before any application

- Exact target database/user/session_user, TLS, owner roles, schema/table/column
  ACLs and RLS; private custody and runtime role separation. No implicit grants.
- `pg_attribute`: exact types/nullability/defaults for all source columns,
  especially WRITE policy flags (cancel/reschedule default FALSE), sender_digest,
  confirmation snapshots, occupancy/version/revision/digest fields and pending.
- `pg_constraint` plus `pg_get_constraintdef(oid)`: verify the ACTUAL generated
  `trinity_test_booking_claim_state_check` before its historical DROP; exact
  `confirmed_create_v2_shape`, `confirmed_create_v2_required`,
  `create_origin_release_v1_shape`, `bookings_occupancy_v2_shape`,
  `operations_occupancy_v2_shape`, `applied_events_occupancy_v2_shape` definitions
  and validation state. Names alone do not prove an equivalent schema.
- Validate unique indexes/PKs and FKs with `pg_index`/`pg_constraint`: family
  `(clinic_id,event_digest,sender_digest)` identity; booking/slot origin links;
  Morpheus operation->booking and applied_event->operation/booking;
  cancellation confirmation FKs are DEFERRABLE INITIALLY DEFERRED as specified.
- `pg_trigger`/`pg_proc`, `pg_get_triggerdef`/`pg_get_functiondef`: exact immutable
  family confirmation/calendar/cancel functions, enabled triggers, owner and
  SECURITY INVOKER status; existing WRITE revision trigger must remain intact.
- Read-only unresolved-journal/booking.pending scan, exact v3 lineage projection
  and source/destination holds; no legacy row backfill, auto-reconciliation,
  delete, expiry cleanup or silent release. Unknown evidence stops application.
- Confirm all actual writers use the same clinic/professional advisory lock and
  v3 projection with READ COMMITTED, and are stopped/drained by durable fence
  before separately approved migration; mixed v2/v3 producers are forbidden.
- After an authorized isolated application: repeat catalog definitions and
  constraints/immutability negative tests, then rollback/reset that isolated DB.

No actual target catalogs were queried in this audit. No SQL, grants, approval,
credential changes, remote publication or deployment were executed.

The real-PG signed-ingest fixtures additionally require unchanged family_calendar_availability_v1.sql and family_calendar_audit_outcomes_v1.sql, before composing their READ/ingest path. Both blob SHAs match runtime base and PR184; they are included in the ten-file provenance record, not new migrations.
