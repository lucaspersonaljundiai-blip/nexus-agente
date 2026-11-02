-- LOCAL PROPOSAL. No execution/ownership/GRANT approval. Default rollback.
-- Existing private maintenance owner only; never grant runtime write access.
BEGIN;
-- Separate narrow authorization: old private_approvals only authorize refresh
-- and MUST NOT be repurposed as CLOSE_UNKNOWN_ONLY authority. Owner-provisioned
-- only after an explicit future user approval; no runtime SELECT/write grants.
CREATE TABLE nexus_pilot_refresh_v1.quarantine_authorities (
 reconciliation_id TEXT PRIMARY KEY CHECK(reconciliation_id ~ '^[0-9a-f]{64}$'),
 payload JSONB NOT NULL CHECK(jsonb_typeof(payload)='object' AND payload->>'action'='CLOSE_UNKNOWN_ONLY'),
 approved_by TEXT NOT NULL CHECK(length(approved_by)>0),
 valid_until TIMESTAMPTZ NOT NULL,
 revoked BOOLEAN NOT NULL DEFAULT FALSE
);
-- Durable administrative attempt is distinct from the original execution claim.
-- An authenticated adapter must insert/COMMIT this once BEFORE close transaction;
-- lost ACK means stop, no reattempt. No approval is manufactured by this table.
CREATE TABLE nexus_pilot_refresh_v1.quarantine_attempts (
 reconciliation_id TEXT PRIMARY KEY CHECK(reconciliation_id ~ '^[0-9a-f]{64}$'),
 group_id BYTEA NOT NULL CHECK(octet_length(group_id)=32),
 run_id TEXT NOT NULL, generation BIGINT NOT NULL CHECK(generation>0),
 authority_preimage_sha256 TEXT NOT NULL CHECK(authority_preimage_sha256 ~ '^[0-9a-f]{64}$'),
 implementation_sha256 TEXT NOT NULL CHECK(implementation_sha256 ~ '^[0-9a-f]{64}$'),
 consumed_at TIMESTAMPTZ NOT NULL,
 UNIQUE(group_id,run_id,generation)
);
CREATE TABLE nexus_pilot_refresh_v1.quarantine_audit (
 reconciliation_id TEXT PRIMARY KEY CHECK(reconciliation_id ~ '^[0-9a-f]{64}$'),
 group_id BYTEA NOT NULL CHECK(octet_length(group_id)=32),
 clinic_id TEXT NOT NULL, run_id TEXT NOT NULL, generation BIGINT NOT NULL CHECK(generation>0),
 owner_nonce TEXT NOT NULL CHECK(owner_nonce ~ '^[0-9a-f]{64}$'),
 custodian_nonce TEXT NOT NULL CHECK(custodian_nonce ~ '^[0-9a-f]{64}$'),
 recorded_at TIMESTAMPTZ NOT NULL,
 historical_outcome TEXT NOT NULL CHECK(historical_outcome='INDETERMINATE_NOT_REPLAYED'),
 operational BOOLEAN NOT NULL CHECK(operational=FALSE),
 evidence JSONB NOT NULL CHECK(jsonb_typeof(evidence)='object'),
 UNIQUE(group_id,run_id,generation),
 FOREIGN KEY(reconciliation_id) REFERENCES nexus_pilot_refresh_v1.quarantine_attempts(reconciliation_id),
 FOREIGN KEY(clinic_id,run_id) REFERENCES public.nexus_family_pilot_window_history(clinic_id,run_id)
);
CREATE FUNCTION nexus_pilot_refresh_v1.reject_quarantine_rewrite() RETURNS trigger
LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'append-only quarantine audit'; END $$;
CREATE TRIGGER quarantine_no_rewrite BEFORE UPDATE OR DELETE
ON nexus_pilot_refresh_v1.quarantine_audit FOR EACH ROW
EXECUTE FUNCTION nexus_pilot_refresh_v1.reject_quarantine_rewrite();
CREATE TRIGGER quarantine_no_truncate BEFORE TRUNCATE
ON nexus_pilot_refresh_v1.quarantine_audit FOR EACH STATEMENT
EXECUTE FUNCTION nexus_pilot_refresh_v1.reject_quarantine_rewrite();
CREATE TRIGGER quarantine_attempt_no_rewrite BEFORE UPDATE OR DELETE
ON nexus_pilot_refresh_v1.quarantine_attempts FOR EACH ROW
EXECUTE FUNCTION nexus_pilot_refresh_v1.reject_quarantine_rewrite();
CREATE TRIGGER quarantine_attempt_no_truncate BEFORE TRUNCATE
ON nexus_pilot_refresh_v1.quarantine_attempts FOR EACH STATEMENT
EXECUTE FUNCTION nexus_pilot_refresh_v1.reject_quarantine_rewrite();
-- Owner remains technically able to change DDL; immutable external archive still required.
ROLLBACK;
