-- REVIEW-ONLY migration specification. NOT executed or wired by this change.
-- Requires existing morpheus_changes_v1 tables; same authority as CREATE.
-- Run only with writers quiesced and reviewed v2 producers/ACL/projection ready.
-- No backfill/default: legacy evidence is unknown, never inferred as zero.
BEGIN;

ALTER TABLE morpheus_changes_v1.bookings
 ADD COLUMN occupancy_version INTEGER,
 ADD COLUMN service_id TEXT,
 ADD COLUMN buffer_before_seconds INTEGER,
 ADD COLUMN buffer_after_seconds INTEGER,
 ADD COLUMN buffer_policy_revision TEXT,
 ADD COLUMN buffer_policy_digest TEXT,
 ADD COLUMN occupancy_digest TEXT,
 ADD COLUMN origin_claim_reference TEXT;

ALTER TABLE morpheus_changes_v1.operations
 ADD COLUMN occupancy_version INTEGER,
 ADD COLUMN source_booking_revision BIGINT,
 ADD COLUMN source_occupancy_digest TEXT,
 ADD COLUMN source_starts TIMESTAMPTZ,
 ADD COLUMN source_ends TIMESTAMPTZ,
 ADD COLUMN source_service_id TEXT,
 ADD COLUMN source_buffer_before_seconds INTEGER,
 ADD COLUMN source_buffer_after_seconds INTEGER,
 ADD COLUMN source_buffer_policy_revision TEXT,
 ADD COLUMN source_buffer_policy_digest TEXT,
 ADD COLUMN target_service_id TEXT,
 ADD COLUMN target_buffer_before_seconds INTEGER,
 ADD COLUMN target_buffer_after_seconds INTEGER,
 ADD COLUMN target_buffer_policy_revision TEXT,
 ADD COLUMN target_buffer_policy_digest TEXT,
 ADD COLUMN target_occupancy_digest TEXT,
 ADD COLUMN confirmation_reference TEXT,
 ADD COLUMN confirmation_digest TEXT,
 ADD COLUMN occupancy_fingerprint TEXT;

ALTER TABLE morpheus_changes_v1.applied_events
 ADD COLUMN source_booking_revision BIGINT,
 ADD COLUMN source_occupancy_digest TEXT,
 ADD COLUMN result_occupancy_digest TEXT,
 ADD COLUMN occupancy_fingerprint TEXT;

-- COALESCE(...,FALSE) is essential: SQL CHECK alone accepts UNKNOWN/NULL.
ALTER TABLE morpheus_changes_v1.bookings
 ADD CONSTRAINT bookings_occupancy_v2_shape CHECK (COALESCE(
   (occupancy_version IS NULL AND service_id IS NULL
    AND buffer_before_seconds IS NULL AND buffer_after_seconds IS NULL
    AND buffer_policy_revision IS NULL AND buffer_policy_digest IS NULL
    AND occupancy_digest IS NULL AND origin_claim_reference IS NULL)
   OR
   (occupancy_version=2 AND isfinite(starts) AND isfinite(ends)
    AND ends-starts<=INTERVAL '24 hours' AND length(service_id) BETWEEN 1 AND 250
    AND buffer_before_seconds BETWEEN 0 AND 86400
    AND buffer_after_seconds BETWEEN 0 AND 86400
    AND length(buffer_policy_revision) BETWEEN 1 AND 250
    AND buffer_policy_digest ~ '^[0-9a-f]{64}$'
    AND occupancy_digest ~ '^[0-9a-f]{64}$'
    AND octet_length(origin_claim_reference) BETWEEN 1 AND 16384), FALSE));

ALTER TABLE morpheus_changes_v1.operations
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
   (occupancy_version=2 AND source_booking_revision>=0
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

ALTER TABLE morpheus_changes_v1.applied_events
 ADD CONSTRAINT applied_events_occupancy_v2_shape CHECK (COALESCE(
   (source_booking_revision IS NULL AND source_occupancy_digest IS NULL
    AND result_occupancy_digest IS NULL AND occupancy_fingerprint IS NULL)
   OR
   (source_booking_revision>=0 AND source_booking_revision<9223372036854775807
    AND revision-1=source_booking_revision
    AND source_occupancy_digest ~ '^[0-9a-f]{64}$'
    AND occupancy_fingerprint ~ '^[0-9a-f]{64}$'
    AND ((result_occupancy_digest IS NULL AND resulting_etag IS NULL)
      OR (result_occupancy_digest ~ '^[0-9a-f]{64}$' AND resulting_etag IS NOT NULL))), FALSE));

-- No tables, triggers, grants, extensions, occupancy rows or policy approvals
-- are created. Shape constraints do not verify cross-table provenance/digests.
COMMIT;

