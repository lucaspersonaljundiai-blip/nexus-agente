-- REVIEW SPECIFICATION ONLY. NOT executed/provisioned; no grant INSERT or role.
-- A separately authenticated DBA owns this schema, table, trigger and sequence.
-- Service role: SELECT only, nonowner, no memberships/elevation/definer escape.
-- Shared DSN principal is SERVICE-wide, NOT an isolated worker or human identity.
CREATE SCHEMA nexus_google_service_delegation_v1;
CREATE SEQUENCE nexus_google_service_delegation_v1.revision_seq AS BIGINT NO CYCLE;
CREATE TABLE nexus_google_service_delegation_v1.delegations (
 binding_hash BYTEA PRIMARY KEY CHECK(octet_length(binding_hash)=32),
 revision BIGINT NOT NULL CHECK(revision>0),
 valid_from TIMESTAMPTZ NOT NULL,
 valid_until TIMESTAMPTZ NOT NULL,
 authorized BOOLEAN NOT NULL DEFAULT FALSE,
 revoked BOOLEAN NOT NULL DEFAULT TRUE,
 key_id TEXT NOT NULL,
 nonce BYTEA NOT NULL CHECK(octet_length(nonce)=12),
 ciphertext BYTEA NOT NULL,
 CHECK(isfinite(valid_from) AND isfinite(valid_until) AND valid_until>valid_from)
);
CREATE FUNCTION nexus_google_service_delegation_v1.bump_revision() RETURNS trigger
 LANGUAGE plpgsql SET search_path=pg_catalog AS $$
BEGIN
 NEW.revision := nextval('nexus_google_service_delegation_v1.revision_seq'::regclass);
 RETURN NEW;
END;
$$;
CREATE TRIGGER delegation_revision BEFORE INSERT OR UPDATE
 ON nexus_google_service_delegation_v1.delegations FOR EACH ROW
 EXECUTE FUNCTION nexus_google_service_delegation_v1.bump_revision();
-- HMAC locator uses existing operator-store index helper, purpose
-- 'database-service-delegation-v1', over exact binding dictionary:
-- database_oid/name, role_oid/name, sponsor_operator_id, clinic_id, calendar_id,
-- google_account, service_id, professional_id, unit_id, purpose, credential_ref.
-- OIDs are JSON integers, all other values strings. Exact encrypted payload is
-- that binding plus grant_ref, AEAD purpose identical and AAD=locator.
-- purpose is calendar_read OR calendar_create: separate approvals, no inference.
-- credential_ref pins a credential but proves neither its existence nor consent.
-- Human session/grants/OAuth and actual request authority remain independent.
-- Role OID/name are scoped to the trusted DB cluster. Drop/recreate, rename,
-- backup restore, OID reuse or authority migration require explicit reconciliation
-- and fresh authorized provisioning; never rebind a stale row automatically.
-- Runtime cannot mutate/reset sequence/disable trigger. No PUBLIC execute/write,
-- SECURITY DEFINER escape, role membership or schema CREATE may defeat custody.
-- Reader requires PG16+ original SCRAM SYSTEM_USER matching session/current_user.
-- Missing schema/auth profile/least privilege fails closed. No routes or factory.
