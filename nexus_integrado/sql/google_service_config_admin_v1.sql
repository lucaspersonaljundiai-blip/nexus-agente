-- REVIEW SPECIFICATION ONLY. No runtime migration or provisioning is supplied.
-- Separate protected administrative role grants, NOT approved configuration,
-- Google consent, Calendar WRITE, worker delegation, or booking confirmation.
-- Existing login/link permissions are NEVER backfilled into these grants.
CREATE SCHEMA nexus_service_config_admin_v1;
CREATE SEQUENCE nexus_service_config_admin_v1.revision_seq AS BIGINT NO CYCLE;
CREATE TABLE nexus_service_config_admin_v1.grants (
 binding_hash BYTEA PRIMARY KEY CHECK(octet_length(binding_hash)=32),
 revision BIGINT NOT NULL CHECK(revision>0),
 valid_from TIMESTAMPTZ NOT NULL,
 valid_until TIMESTAMPTZ NOT NULL CHECK(valid_until>valid_from),
 permission_enabled BOOLEAN NOT NULL DEFAULT FALSE,
 paused BOOLEAN NOT NULL DEFAULT TRUE,
 revoked BOOLEAN NOT NULL DEFAULT TRUE,
 key_id TEXT NOT NULL,
 nonce BYTEA NOT NULL CHECK(octet_length(nonce)=12),
 ciphertext BYTEA NOT NULL
);
CREATE FUNCTION nexus_service_config_admin_v1.bump_revision() RETURNS trigger
 LANGUAGE plpgsql SET search_path=pg_catalog AS $$
BEGIN
 NEW.revision := nextval('nexus_service_config_admin_v1.revision_seq'::regclass);
 RETURN NEW;
END;
$$;
CREATE TRIGGER grant_revision BEFORE INSERT OR UPDATE
 ON nexus_service_config_admin_v1.grants FOR EACH ROW
 EXECUTE FUNCTION nexus_service_config_admin_v1.bump_revision();
-- revision is the authorization fence; it advances on EVERY update and survives
-- delete/reinsert via the noncycling sequence. Never reset/restart the sequence.
-- HMAC uses existing operator custody: purpose service-config-administrator-v1,
-- ordered [issuer,subject,operator_id,clinic_id,calendar_id,service_id,
-- professional_id,unit_id]. Cipher purpose is the same, locator=binding_hash.
-- Exact encrypted keys: these 8 binding fields, grant_ref, permission.
-- permission must equal approve_service_config. No wildcard scope or fallback.
-- Subject must be verified Google OIDC sub; never email or caller account input.
-- Runtime role: SELECT only, no sequence, table/schema ownership, INSERT/UPDATE,
-- DELETE, trigger-disable or administrative rights. Administrative provisioning
-- requires separately authenticated authorized clinic authority and audit.
-- No such provisioning or real role grant is implemented/executed here.
-- Existing independent AES/HMAC key custody is reused; no keys stored in SQL.
-- Connections require bounded TLS/timeouts, READ COMMITTED and redacted logging.
