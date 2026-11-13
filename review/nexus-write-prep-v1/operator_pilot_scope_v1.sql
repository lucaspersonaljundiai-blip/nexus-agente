-- REVIEW SPECIFICATION ONLY. Do not execute automatically.
-- This table records an independently approved operator scope; it issues no
-- grant and is NOT a substitute for current READ/WRITE policy or a session.
CREATE SCHEMA nexus_operator_pilot_scope_v1;
CREATE SEQUENCE nexus_operator_pilot_scope_v1.revision_seq AS BIGINT NO CYCLE;
CREATE TABLE nexus_operator_pilot_scope_v1.scopes (
 binding_hash BYTEA PRIMARY KEY CHECK (octet_length(binding_hash)=32),
 revision BIGINT NOT NULL CHECK (revision>0),
 valid_until TIMESTAMPTZ NOT NULL,
 enabled BOOLEAN NOT NULL DEFAULT FALSE,
 revoked BOOLEAN NOT NULL DEFAULT TRUE,
 key_id TEXT NOT NULL, nonce BYTEA NOT NULL CHECK(octet_length(nonce)=12),
 ciphertext BYTEA NOT NULL
);
CREATE FUNCTION nexus_operator_pilot_scope_v1.bump_revision() RETURNS trigger
 LANGUAGE plpgsql SET search_path=pg_catalog AS $$
BEGIN
 NEW.revision := nextval('nexus_operator_pilot_scope_v1.revision_seq'::regclass);
 RETURN NEW;
END;
$$;
CREATE TRIGGER operator_pilot_scope_revision BEFORE INSERT OR UPDATE
 ON nexus_operator_pilot_scope_v1.scopes FOR EACH ROW
 EXECUTE FUNCTION nexus_operator_pilot_scope_v1.bump_revision();
-- Administrator must establish immutable audit, exact AEAD payload and
-- explicit revocation under a separate approved process. No backfill.
-- Runtime needs schema USAGE and table SELECT only; no ownership, INSERT,
-- UPDATE, DELETE, TRUNCATE, REFERENCES, TRIGGER, CREATE, sequence USAGE/UPDATE,
-- sequence reset, trigger-disable or grant-option.
-- No actual role names, grants, rows, bootstrap or activation are supplied.

