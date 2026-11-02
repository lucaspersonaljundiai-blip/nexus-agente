# Booking episode integration — LOCAL REVIEW ONLY

Base: PR189 `d112e309c7592de105448ec0f42806ecb28164ab`, verified through GitHub read-only. No push, PR mutation, CI, migration, grants, flags, external provider, or deployment was performed.

## Implemented slice in the existing engine

- `BookingBinding.episode_id` is optional; its absence encodes the original v1 bytes exactly. Final v2 IDs use a separate domain and the clinic, patient, authenticated ingest event and exact persisted-offer hash. Proposal templates remain v1 and are never rewritten. The codec alone is **not** consent/creation authority; the earlier unauthorised contract adapter is not used as authority.
- The existing `confirm` branch derives the final binding, persists post-selection revalidation, checks all predecessors under the shared occupancy lock and patient lock, then inserts a new immutable source and stages the existing journal in the same transaction. The journal owner repeats predecessor validation after checking the durable source. No second booking engine/store exists.
- Explicit `REINICIAR`/`NEXUS PILOTO` opens a new questionnaire after a booked session only with positively verified cancellation lineage. Fresh booking confirmation, availability, consent, current configuration, TTL/window and worker fences still apply. Waitlist interest is not booking consent.
- Every predecessor must have its exact applied journal/origin and inactive/no-pending ChangeStore booking. The real v3 projector validates receipts and revisions. Missing source, UNKNOWN, timeout/lost-ACK state, rejected/conflicted CREATE, or remaining occupancy cannot authorize a successor.
- IDs remain stable across deduplication/recovery. Cancellation confirmations are scoped to booking + revision; revisions remain 0/1 inside each episode. Historical cancellation recovery uses its original booking, never the newest contact booking. Briefing/doctor joins use the exact source event. Existing recipient custody already used exact source and was retained.
- Episode reporting retains historical entries and ledger states; old report callers fail closed on migrated schema rather than silently overwriting by role. Reporting is not release/availability proof.

## Default OFF / bounded behavior

`FamilyCalendarProviderPG(..., episodes_enabled=False)` remains the default. No active host configuration was changed. Enabling requires a separately approved coordinated binary/schema/column-privilege review. Old binaries/writers are intentionally incompatible after the key migration; do not claim safe old-binary rollback.

This slice supports successors only within the same configured professional. Cross-professional history fails closed (globally ordered resource-lock transfer is not implemented). History above the existing configured bound fails closed. Cancellation, not an inferred no-effect or expired offer, is the supported release condition.

## Schema review, NOT applied

`booking_episode_v2_REVIEW_ONLY.sql` checks PostgreSQL **16.15**, locks affected tables, validates historical provenance, backfills `v1:<source-event>`, and replaces lifetime contact/slot keys with immutable episode/exact-source keys. Journal booking/event uniqueness remains. Cancel confirmation keys include booking_id; full booking rows and confirmed cancellations remain immutable. Missing legacy provenance aborts rather than fabricating identity. It ends in **ROLLBACK** and contains no grants.

Actual migrations, constraints, SQL parser/server behavior, RLS/ACL coverage for new columns and real PostgreSQL concurrency have **not** been validated. Existing grants are not relaxed. The six new PG cases are prepared in the existing harness location; dependencies must come from the pinned repository's canonical fixture. No new CI/server was introduced. Local PostgreSQL16.15 was unavailable; PG17 is not an accepted substitute.

## Verification

- **156 offline tests PASS** in the existing `dependency-fix/clean-venv` (psycopg3.2.10). Result: `offline-results-final.txt` in local evidence directory.
- Four composed cases run actual ingest/journal + admission/projector on one scripted cursor: canceled v1 → episode2, explicitly seeded cancellation2 → episode3, old event replay preserves history, UNKNOWN2 blocks restart, malformed receipt blocks insertion, and late journal failure rolls back the new simulated episode while preserving history. HTTP signatures, configuration/provider checks and owner prepare are doubles there; real prepare's new guard has separate tests. Cancellation rows are seeded external-result fixtures, not an executed provider cancellation. The fixture now snapshots all episode/history/terminal ledgers for its simulated rollback; it still does not establish PostgreSQL atomicity. This is **not E2E**.
- Concurrent winner/overlapping-alias tests use a Python lock simulation. They do not prove PostgreSQL serialization.
- **6 PG cases SKIPPED**, not passed/executed: rollback/history, cancellation fixture + synthetic schema successor, event uniqueness, per-booking revision, exact FK, old-writer/history mutation denial.
- Independent review checked source isolation, recovery, custody, DDL/writer coordination and the report/prepare corrections. No remaining code blocker was identified within this bounded slice; server acceptance remains pending.

## Baseline fixture reconciliation

All eight modified runtime files were fetched at the exact pin: six match the supplied snapshot byte-for-byte, two differ only by a final empty line. The snapshot's deadline fixture was stale; its exact already-published remote version was inspected and restored locally (not part of this patch). The missing confirmation-provenance SQL prerequisite was restored from a remote-hash-matching canonical copy (not a new migration/change). The cancellation host fixture still computed identities for `clinic` while the current authenticated host fixture uses `nexus-piloto`; this patch fixes only that test identity, retaining real guards. Baseline failures were reproduced before correction. No prior snapshots or the separate release-regression package were modified.

## Package relationship (no overlapping stack required)

This standalone 17-file patch is against HEAD d112e309, not against another unpublished package. It does not depend on or include the earlier six-file `booking-episode-cohesive` codec/adapter proposal: those remain unwired and are superseded as the proposed implementation route by this existing-engine patch, not silently published. No files from that package were overwritten.

It does not depend on `release-regression`'s three-file patch. The one shared file, `test_family_cancel_integration_pg.py`, intentionally contains the byte-identical already-reviewed fixture correction from that package after inspection. Its two other PG regression/manifest files are not included or required here. Do not apply both full patches as a stack: use this standalone episode patch, or separately consolidate/deduplicate the release-regression tests and refresh their source manifest if a future combined publication is requested. Previous packages remain intact.
