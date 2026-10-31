-- REVIEW ONLY. Not executed. Requires the full family_cancel_integration_v3 chain.
-- Reuses existing confirmation table, ChangeStore, outbox and common lock.
-- No data migration/backfill, grants, runtime bootstrap or policy activation.
BEGIN;
ALTER TABLE nexus_google_write_policy_v1.policies
 ADD COLUMN reschedule_authorized BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE trinity_test_booking_claim
 DROP CONSTRAINT create_origin_release_v1_shape,
 ADD CONSTRAINT create_origin_release_v1_shape CHECK (
  (occupancy_version IS NULL AND occupancy_revision IS NULL AND occupancy_state IS NULL
   AND buffer_policy_revision IS NULL AND buffer_policy_digest IS NULL
   AND occupancy_digest IS NULL AND occupancy_release_json IS NULL)
  OR
  (occupancy_version IS NOT NULL AND occupancy_version IN (2,3)
   AND schema_version IS NOT DISTINCT FROM 2
   AND occupancy_revision IS NOT NULL AND occupancy_revision>0
   AND occupancy_state IS NOT NULL AND occupancy_state IN ('held','superseded','cancelled')
   AND buffer_policy_revision IS NOT NULL AND octet_length(buffer_policy_revision) BETWEEN 1 AND 250
   AND buffer_policy_digest IS NOT NULL AND buffer_policy_digest ~ '^[0-9a-f]{64}$'
   AND occupancy_digest IS NOT NULL AND occupancy_digest ~ '^[0-9a-f]{64}$'
   AND ((occupancy_state='held' AND occupancy_release_json IS NULL)
     OR ((occupancy_version=2 AND occupancy_state IN ('superseded','cancelled')
         OR occupancy_version=3 AND occupancy_state IN ('cancelled','superseded') AND occupancy_revision=2)
         AND occupancy_revision>=2 AND state='applied' AND occupancy_release_json IS NOT NULL
         AND octet_length(occupancy_release_json) BETWEEN 1 AND 8192))
   AND (occupancy_version=2 OR occupancy_state='held' AND occupancy_revision=1
        OR occupancy_state IN ('cancelled','superseded') AND occupancy_revision=2)));

-- REVIEW DEFAULT: separate explicit migration approval required to commit.
ROLLBACK;
