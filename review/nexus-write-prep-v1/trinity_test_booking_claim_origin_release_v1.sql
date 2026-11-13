-- SPECIFICATION ONLY. NOT executed, provisioned, or runtime-wired.
-- Add to the EXISTING confirmed-v2 claim table; no new journal/ledger.
-- Requires separately reviewed migration/ACLs and protected immutable producers.
-- Legacy rows remain NULL and unavailable to mixed-lane projection/release.
-- No backfill, default approval, automatic expiry release or DELETE is provided.
ALTER TABLE trinity_test_booking_claim
 ADD COLUMN occupancy_version INTEGER,
 ADD COLUMN occupancy_revision BIGINT,
 ADD COLUMN occupancy_state TEXT,
 ADD COLUMN buffer_policy_revision TEXT,
 ADD COLUMN buffer_policy_digest TEXT,
 ADD COLUMN occupancy_digest TEXT,
 ADD COLUMN occupancy_release_json TEXT,
 ADD CONSTRAINT create_origin_release_v1_shape CHECK (
  (occupancy_version IS NULL AND occupancy_revision IS NULL AND occupancy_state IS NULL
   AND buffer_policy_revision IS NULL AND buffer_policy_digest IS NULL
   AND occupancy_digest IS NULL AND occupancy_release_json IS NULL)
  OR
  (occupancy_version IS NOT NULL AND occupancy_version=2
   AND schema_version IS NOT DISTINCT FROM 2
   AND occupancy_revision IS NOT NULL AND occupancy_revision>0
   AND occupancy_state IS NOT NULL AND occupancy_state IN ('held','superseded','cancelled')
   AND buffer_policy_revision IS NOT NULL AND octet_length(buffer_policy_revision) BETWEEN 1 AND 250
   AND buffer_policy_digest IS NOT NULL AND buffer_policy_digest ~ '^[0-9a-f]{64}$'
   AND occupancy_digest IS NOT NULL AND occupancy_digest ~ '^[0-9a-f]{64}$'
   AND ((occupancy_state='held' AND occupancy_release_json IS NULL)
     OR (occupancy_state IN ('superseded','cancelled') AND occupancy_revision>=2 AND state='applied'
         AND occupancy_release_json IS NOT NULL
         AND octet_length(occupancy_release_json) BETWEEN 1 AND 8192))));
-- Producer explicitly stores occupancy_revision=1, occupancy_state='held',
-- immutable original buffer-policy evidence and occupancy digest. No default.
-- Hook may UPDATE only occupancy_state/revision/release_json/updated_at, and only
-- on exact applied-row CAS within the SAME ChangeStore transaction. Original
-- state='applied', canonical confirmation, event, execution/fence and buffers stay.
-- Typed hashes/references are NOT authenticated human consent or policy proof.
-- Caller must acquire resource lock BEFORE booking/operation row locks or CAS.
-- Hook lock reacquisition is defensive/reentrant, not a lock-order repair.
-- All participating writers must use shared clinic/professional lock, separate
-- post-lock projection SELECT, and the same READ COMMITTED PostgreSQL authority.
-- Shared projection is NOT implemented here; current CREATE owner counts every
-- row and remains isolated. Morpheus future columns/immutable applied-event ACLs,
-- digest producer/golden vectors, real PG concurrency and rollback remain gates.
-- Missing data/provenance fails closed. Unknown provider result cannot release.
-- Lost final COMMIT ACK may conceal a complete atomic handoff: no write retry;
-- reconcile exact booking/applied-event/release by reads. Never promise physical
-- hold retention after an uncertain COMMIT. Never silently reset/reuse revisions.

