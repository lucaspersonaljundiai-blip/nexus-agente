-- V6 WRITE isolation: REVIEW MATERIAL, not applied by any application.
-- Requires separately authorized private admin execution and pre-existing
-- nexus_v6_runtime LOGIN, NOINHERIT, NOSUPERUSER, NOCREATEROLE,
-- NOCREATEDB, NOREPLICATION, NOBYPASSRLS, no memberships, secret held privately.
-- Owner must remain nexus_inbox_teste in nexus_whatsapp_inbox_teste.
-- No policy INSERT, token copy, legacy alteration, OAuth or Calendar operation.
BEGIN;
SET LOCAL statement_timeout='10s';
SET LOCAL lock_timeout='2s';
DO $$ BEGIN
 IF current_database()<>'nexus_whatsapp_inbox_teste'
    OR current_user<>'nexus_inbox_teste' OR session_user<>current_user
    OR NOT EXISTS(SELECT 1 FROM pg_roles WHERE rolname='nexus_v6_runtime'
      AND rolcanlogin AND NOT rolinherit AND NOT rolsuper AND NOT rolcreaterole
      AND NOT rolcreatedb AND NOT rolreplication AND NOT rolbypassrls)
    OR EXISTS(SELECT 1 FROM pg_auth_members WHERE member=
      (SELECT oid FROM pg_roles WHERE rolname='nexus_v6_runtime'))
 THEN RAISE EXCEPTION 'V6 WRITE target/role mismatch'; END IF;
END $$;

CREATE SCHEMA nexus_v6_google_write_oauth_v1;
CREATE TABLE nexus_v6_google_write_oauth_v1.intents (
 state_hash BYTEA PRIMARY KEY CHECK (octet_length(state_hash)=32),
 context_hash BYTEA NOT NULL CHECK (octet_length(context_hash)=32),
 expires_at TIMESTAMPTZ NOT NULL,
 key_id TEXT NOT NULL, nonce BYTEA NOT NULL CHECK (octet_length(nonce)=12),
 ciphertext BYTEA NOT NULL
);


CREATE TABLE nexus_v6_google_write_oauth_v1.credential_locks (
 binding_hash BYTEA PRIMARY KEY CHECK (octet_length(binding_hash)=32),
 owner_hash BYTEA NOT NULL CHECK (octet_length(owner_hash)=32)
);
CREATE TABLE nexus_v6_google_write_oauth_v1.credentials (
 binding_hash BYTEA PRIMARY KEY CHECK (octet_length(binding_hash)=32),
 credential_ref BYTEA UNIQUE NOT NULL CHECK (octet_length(credential_ref)=32),
 enrollment_hash BYTEA UNIQUE NOT NULL CHECK (octet_length(enrollment_hash)=32),
 key_id TEXT NOT NULL, nonce BYTEA NOT NULL CHECK (octet_length(nonce)=12),
 ciphertext BYTEA NOT NULL
);


CREATE SCHEMA nexus_v6_google_write_policy_v1;
CREATE SEQUENCE nexus_v6_google_write_policy_v1.revision_seq AS BIGINT NO CYCLE;
CREATE TABLE nexus_v6_google_write_policy_v1.policies (
 binding_hash BYTEA PRIMARY KEY CHECK (octet_length(binding_hash)=32),
 revision BIGINT NOT NULL CHECK (revision>0),
 valid_until TIMESTAMPTZ NOT NULL,
 write_enrollment_authorized BOOLEAN NOT NULL DEFAULT FALSE,
 clinic_write_consented BOOLEAN NOT NULL DEFAULT FALSE,
 create_authorized BOOLEAN NOT NULL DEFAULT FALSE,
 refresh_authorized BOOLEAN NOT NULL DEFAULT FALSE,
 cancel_authorized BOOLEAN NOT NULL DEFAULT FALSE,
 reschedule_authorized BOOLEAN NOT NULL DEFAULT FALSE,
 paused BOOLEAN NOT NULL DEFAULT TRUE, revoked BOOLEAN NOT NULL DEFAULT TRUE,
 key_id TEXT NOT NULL, nonce BYTEA NOT NULL CHECK (octet_length(nonce)=12),
 ciphertext BYTEA NOT NULL
);
CREATE FUNCTION nexus_v6_google_write_policy_v1.bump_revision() RETURNS trigger
 LANGUAGE plpgsql SET search_path=pg_catalog AS $$
BEGIN
 NEW.revision := nextval('nexus_v6_google_write_policy_v1.revision_seq'::regclass);
 RETURN NEW;
END;
$$;
CREATE TRIGGER policy_revision BEFORE INSERT OR UPDATE
 ON nexus_v6_google_write_policy_v1.policies FOR EACH ROW
 EXECUTE FUNCTION nexus_v6_google_write_policy_v1.bump_revision();

REVOKE ALL ON SCHEMA nexus_v6_google_write_oauth_v1, nexus_v6_google_write_policy_v1
 FROM PUBLIC, nexus_pilot_runtime_v1, nexus_v6_runtime;
REVOKE ALL ON ALL TABLES IN SCHEMA nexus_v6_google_write_oauth_v1, nexus_v6_google_write_policy_v1
 FROM PUBLIC, nexus_pilot_runtime_v1, nexus_v6_runtime;
REVOKE ALL ON ALL SEQUENCES IN SCHEMA nexus_v6_google_write_policy_v1
 FROM PUBLIC, nexus_pilot_runtime_v1, nexus_v6_runtime;
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA nexus_v6_google_write_policy_v1
 FROM PUBLIC, nexus_pilot_runtime_v1, nexus_v6_runtime;
GRANT USAGE ON SCHEMA nexus_v6_google_write_oauth_v1, nexus_v6_google_write_policy_v1
 TO nexus_v6_runtime;
GRANT SELECT, INSERT, DELETE ON ALL TABLES IN SCHEMA nexus_v6_google_write_oauth_v1
 TO nexus_v6_runtime;
GRANT SELECT ON nexus_v6_google_write_policy_v1.policies TO nexus_v6_runtime;
COMMIT;
