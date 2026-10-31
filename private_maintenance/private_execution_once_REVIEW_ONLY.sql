-- REVIEW ONLY; separately reviewed code requires this schema. Not applied.
-- Existing protected private approval owner; no GRANT/approval/claim issued here.
BEGIN;
ALTER TABLE nexus_pilot_refresh_v1.private_approvals
 ADD COLUMN execution_claim_nonce TEXT,
 ADD COLUMN execution_claimed_at TIMESTAMPTZ,
 ADD CONSTRAINT private_execution_claim_shape CHECK (
   (execution_claim_nonce IS NULL AND execution_claimed_at IS NULL) OR
   (execution_claim_nonce IS NOT NULL AND execution_claim_nonce ~ '^[0-9a-f]{64}$' AND execution_claimed_at IS NOT NULL));
CREATE FUNCTION nexus_pilot_refresh_v1.keep_execution_claim() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
 IF OLD.execution_claim_nonce IS NOT NULL THEN
   IF TG_OP='DELETE' THEN RAISE EXCEPTION 'Consumed private execution retained'; END IF;
   IF (NEW.group_id,NEW.run_id,NEW.custodian_nonce,NEW.execution_claim_nonce,NEW.execution_claimed_at)
       IS DISTINCT FROM (OLD.group_id,OLD.run_id,OLD.custodian_nonce,OLD.execution_claim_nonce,OLD.execution_claimed_at) THEN
     RAISE EXCEPTION 'Private execution claim is write-once';
   END IF;
 END IF;
 IF TG_OP='DELETE' THEN RETURN OLD; END IF;
 RETURN NEW;
END;
$$;
CREATE TRIGGER private_execution_claim_write_once
 BEFORE UPDATE OR DELETE ON nexus_pilot_refresh_v1.private_approvals
 FOR EACH ROW EXECUTE FUNCTION nexus_pilot_refresh_v1.keep_execution_claim();
-- Runtime has no private approval privileges; owner/principal/ACL checks remain.
-- No TTL, reset, reap, unclaim or automatic retry. Runtime code never applies this DDL.
CREATE FUNCTION nexus_pilot_refresh_v1.deny_execution_claim_truncate() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
 RAISE EXCEPTION 'Private execution approval history cannot be truncated';
END;
$$;
CREATE TRIGGER private_execution_claim_no_truncate
 BEFORE TRUNCATE ON nexus_pilot_refresh_v1.private_approvals
 FOR EACH STATEMENT EXECUTE FUNCTION nexus_pilot_refresh_v1.deny_execution_claim_truncate();
ROLLBACK;
