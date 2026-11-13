-- REVIEW ONLY: NOT EXECUTED. Stage A enrollment-only. Exact LIVE 1ec1bebc.
-- Separate approval required; run with protected migration owner, never runtime.
-- No policies, credential values, CREATE authority or Google network calls.
BEGIN;
SET LOCAL lock_timeout='2s';
SET LOCAL statement_timeout='10s';

CREATE SCHEMA nexus_google_write_policy_v1;
CREATE SEQUENCE nexus_google_write_policy_v1.revision_seq AS BIGINT NO CYCLE;
CREATE TABLE nexus_google_write_policy_v1.policies (
 binding_hash BYTEA PRIMARY KEY CHECK (octet_length(binding_hash)=32),
 revision BIGINT NOT NULL CHECK (revision>0),
 valid_until TIMESTAMPTZ NOT NULL,
 write_enrollment_authorized BOOLEAN NOT NULL DEFAULT FALSE,
 clinic_write_consented BOOLEAN NOT NULL DEFAULT FALSE,
 create_authorized BOOLEAN NOT NULL DEFAULT FALSE,
 refresh_authorized BOOLEAN NOT NULL DEFAULT FALSE,
 paused BOOLEAN NOT NULL DEFAULT TRUE, revoked BOOLEAN NOT NULL DEFAULT TRUE,
 key_id TEXT NOT NULL, nonce BYTEA NOT NULL CHECK (octet_length(nonce)=12),
 ciphertext BYTEA NOT NULL
);
CREATE FUNCTION nexus_google_write_policy_v1.bump_revision() RETURNS trigger
 LANGUAGE plpgsql SET search_path=pg_catalog AS $$
BEGIN
 NEW.revision := nextval('nexus_google_write_policy_v1.revision_seq'::regclass);
 RETURN NEW;
END;
$$;
CREATE TRIGGER policy_revision BEFORE INSERT OR UPDATE
 ON nexus_google_write_policy_v1.policies FOR EACH ROW
 EXECUTE FUNCTION nexus_google_write_policy_v1.bump_revision();


CREATE SCHEMA nexus_google_write_oauth_v1;
CREATE TABLE nexus_google_write_oauth_v1.intents (
 state_hash BYTEA PRIMARY KEY CHECK (octet_length(state_hash)=32),
 context_hash BYTEA NOT NULL CHECK (octet_length(context_hash)=32),
 expires_at TIMESTAMPTZ NOT NULL,
 key_id TEXT NOT NULL, nonce BYTEA NOT NULL CHECK (octet_length(nonce)=12),
 ciphertext BYTEA NOT NULL
);


CREATE TABLE nexus_google_write_oauth_v1.credential_locks (
 binding_hash BYTEA PRIMARY KEY CHECK (octet_length(binding_hash)=32),
 owner_hash BYTEA NOT NULL CHECK (octet_length(owner_hash)=32)
);
CREATE TABLE nexus_google_write_oauth_v1.credentials (
 binding_hash BYTEA PRIMARY KEY CHECK (octet_length(binding_hash)=32),
 credential_ref BYTEA UNIQUE NOT NULL CHECK (octet_length(credential_ref)=32),
 enrollment_hash BYTEA UNIQUE NOT NULL CHECK (octet_length(enrollment_hash)=32),
 key_id TEXT NOT NULL, nonce BYTEA NOT NULL CHECK (octet_length(nonce)=12),
 ciphertext BYTEA NOT NULL
);

COMMIT;
