-- SPECIFICATION ONLY: NOT EXECUTED. Separate reviewed authorization required.
-- Prerequisites: trinity_test_booking_claim_confirmed_v2.sql and
-- trinity_test_booking_claim_origin_release_v1.sql (verify actual constraint definitions).
-- This modifies ONLY the existing reservation's occupancy shape. Canonical
-- confirmation schema stays 2; occupancy evidence domain becomes explicitly 3.
-- No legacy backfill, privilege/grant, new session, default or automatic release.
-- All writers require the common clinic/professional lock BEFORE row locks and
-- READ COMMITTED projection. Do not mix a v2 writer with a v3 deployment.
BEGIN;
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
     OR (occupancy_version=2 AND occupancy_state IN ('superseded','cancelled')
         AND occupancy_revision>=2 AND state='applied' AND occupancy_release_json IS NOT NULL
         AND octet_length(occupancy_release_json) BETWEEN 1 AND 8192))
   AND (occupancy_version=2 OR occupancy_revision=1)));
COMMIT;
-- v2 rows remain untouched but are REJECTED by the v3 projection. v3 supports
-- only held CREATE with occupancy_revision=1. Terminal applied/conflict/rejected
-- still retain their interval. Remarcação/cancelamento/release are NOT enabled.

