-- SPEC ONLY. No runtime migration. Requires separately authorized DBA execution.
-- Keep original rows/global approval key unchanged. Runtime may INSERT and update
-- state/provider_id_digest ONLY; no DELETE, TRUNCATE, binding UPDATE or DDL.
-- Private authenticated-terminal authority is external; IDs/HMACs are not grants.
BEGIN;
ALTER TABLE nexus_meta_test_reply_attempts
    ADD COLUMN run_binding_digest TEXT,
    ADD COLUMN run_expires_at BIGINT,
    ADD COLUMN source_event_key TEXT;
ALTER TABLE nexus_meta_test_reply_attempts ADD CONSTRAINT private_test_run_shape CHECK (
    (run_binding_digest IS NULL AND run_expires_at IS NULL AND source_event_key IS NULL
      AND inbound_event_key NOT LIKE 'private-test-run-v1:%') OR
    (run_binding_digest IS NOT NULL AND run_binding_digest ~ '^[0-9a-f]{64}$'
      AND run_expires_at IS NOT NULL AND run_expires_at > claimed_at
      AND source_event_key IS NOT NULL AND length(source_event_key)>0
      AND inbound_event_key LIKE 'private-test-run-v1:%'));
-- A fresh source receipt cannot authorize multiple private runs.
CREATE UNIQUE INDEX nexus_meta_private_test_run_source_once
 ON nexus_meta_test_reply_attempts(clinic_id,source_event_key)
 WHERE source_event_key IS NOT NULL;
ALTER TABLE nexus_meta_test_reply_attempts ADD CONSTRAINT private_test_run_source_fk
 FOREIGN KEY(clinic_id,source_event_key)
 REFERENCES nexus_meta_sandbox_events(clinic_id,event_key);
CREATE FUNCTION nexus_meta_private_test_run_immutable() RETURNS trigger
 LANGUAGE plpgsql AS $$
BEGIN
 IF ROW(NEW.clinic_id,NEW.inbound_event_key,NEW.claimed_at,NEW.run_binding_digest,
        NEW.run_expires_at,NEW.source_event_key)
    IS DISTINCT FROM
    ROW(OLD.clinic_id,OLD.inbound_event_key,OLD.claimed_at,OLD.run_binding_digest,
        OLD.run_expires_at,OLD.source_event_key) THEN
   RAISE EXCEPTION 'Immutable private test run binding';
 END IF;
 RETURN NEW;
END $$;
CREATE TRIGGER nexus_meta_private_test_run_immutable BEFORE UPDATE
 ON nexus_meta_test_reply_attempts FOR EACH ROW
 EXECUTE FUNCTION nexus_meta_private_test_run_immutable();
-- This is not an approval provisioner. No grants/roles/approval rows are created.

COMMIT;
