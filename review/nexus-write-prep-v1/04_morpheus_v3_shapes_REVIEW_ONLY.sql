-- REVIEW ONLY. Exact two Morpheus ALTER blocks extracted unchanged from LIVE
-- family_cancel_integration_v3.sql (1ec1bebc). No cancel table/flag/origin release added.
-- Parent source defaults ROLLBACK; this extraction also defaults ROLLBACK.
-- Isolated PG test must explicitly opt into testing extracted DDL in its own transaction.
BEGIN;
ALTER TABLE morpheus_changes_v1.bookings
 DROP CONSTRAINT bookings_occupancy_v2_shape,
 ADD CONSTRAINT bookings_occupancy_v2_shape CHECK (COALESCE(
   (occupancy_version IS NULL AND service_id IS NULL
    AND buffer_before_seconds IS NULL AND buffer_after_seconds IS NULL
    AND buffer_policy_revision IS NULL AND buffer_policy_digest IS NULL
    AND occupancy_digest IS NULL AND origin_claim_reference IS NULL)
   OR
   (occupancy_version IN (2,3) AND isfinite(starts) AND isfinite(ends)
    AND ends-starts<=INTERVAL '24 hours' AND length(service_id) BETWEEN 1 AND 250
    AND buffer_before_seconds BETWEEN 0 AND 86400
    AND buffer_after_seconds BETWEEN 0 AND 86400
    AND length(buffer_policy_revision) BETWEEN 1 AND 250
    AND buffer_policy_digest ~ '^[0-9a-f]{64}$'
    AND occupancy_digest ~ '^[0-9a-f]{64}$'
    AND octet_length(origin_claim_reference) BETWEEN 1 AND 16384), FALSE));

ALTER TABLE morpheus_changes_v1.operations
 DROP CONSTRAINT operations_occupancy_v2_shape,
 ADD CONSTRAINT operations_occupancy_v2_shape CHECK (COALESCE(
   (occupancy_version IS NULL AND source_booking_revision IS NULL
    AND source_occupancy_digest IS NULL AND source_starts IS NULL AND source_ends IS NULL
    AND source_service_id IS NULL AND source_buffer_before_seconds IS NULL
    AND source_buffer_after_seconds IS NULL AND source_buffer_policy_revision IS NULL
    AND source_buffer_policy_digest IS NULL AND target_service_id IS NULL
    AND target_buffer_before_seconds IS NULL AND target_buffer_after_seconds IS NULL
    AND target_buffer_policy_revision IS NULL AND target_buffer_policy_digest IS NULL
    AND target_occupancy_digest IS NULL AND confirmation_reference IS NULL
    AND confirmation_digest IS NULL AND occupancy_fingerprint IS NULL)
   OR
   (occupancy_version IN (2,3) AND source_booking_revision>=0
    AND source_booking_revision<9223372036854775807
    AND source_occupancy_digest ~ '^[0-9a-f]{64}$'
    AND isfinite(source_starts) AND isfinite(source_ends)
    AND source_ends>source_starts AND source_ends-source_starts<=INTERVAL '24 hours'
    AND length(source_service_id) BETWEEN 1 AND 250
    AND source_buffer_before_seconds BETWEEN 0 AND 86400
    AND source_buffer_after_seconds BETWEEN 0 AND 86400
    AND length(source_buffer_policy_revision) BETWEEN 1 AND 250
    AND source_buffer_policy_digest ~ '^[0-9a-f]{64}$'
    AND length(confirmation_reference) BETWEEN 1 AND 250
    AND confirmation_digest ~ '^[0-9a-f]{64}$'
    AND occupancy_fingerprint ~ '^[0-9a-f]{64}$'
    AND (
      (operation='cancel' AND starts=source_starts AND ends=source_ends
       AND target_service_id IS NULL AND target_buffer_before_seconds IS NULL
       AND target_buffer_after_seconds IS NULL AND target_buffer_policy_revision IS NULL
       AND target_buffer_policy_digest IS NULL AND target_occupancy_digest IS NULL)
      OR
      (operation='reschedule' AND length(target_service_id) BETWEEN 1 AND 250
       AND target_buffer_before_seconds BETWEEN 0 AND 86400
       AND target_buffer_after_seconds BETWEEN 0 AND 86400
       AND length(target_buffer_policy_revision) BETWEEN 1 AND 250
       AND target_buffer_policy_digest ~ '^[0-9a-f]{64}$'
       AND target_occupancy_digest ~ '^[0-9a-f]{64}$'
       AND isfinite(starts) AND isfinite(ends) AND ends>starts
       AND ends-starts<=INTERVAL '24 hours')
    )), FALSE));


ROLLBACK;

