-- SPEC ONLY. Requires separate authorized migration; never runtime DDL/backfill.
-- Preserve all original event keys, fingerprints, rows and attempt digests.
BEGIN;
ALTER TABLE nexus_meta_sandbox_events ADD COLUMN provider_id_digest TEXT;
ALTER TABLE nexus_meta_sandbox_events ADD CONSTRAINT sandbox_receipt_digest_shape
 CHECK (provider_id_digest IS NULL OR
        (kind='status' AND provider_id_digest ~ '^[0-9a-f]{64}$'));
CREATE INDEX nexus_meta_sandbox_provider_receipts
 ON nexus_meta_sandbox_events(clinic_id,provider_id_digest)
 WHERE kind='status' AND provider_id_digest IS NOT NULL;
-- Existing rows remain NULL. No fabricated linkage from timestamps, no UPDATE.
-- Callback role must not UPDATE/DELETE existing immutable events. Existing
-- authenticated ingress and same clinic/index-key/test-channel custody required.
COMMIT;
