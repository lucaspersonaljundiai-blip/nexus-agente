-- SPECIFICATION ONLY: no DDL, roles, approvals or content provisioned by runtime.
-- CONFIGURATION custody, not a booking/occupancy journal. Separate explicit
-- approve_service_config grants must already exist; Google login is insufficient.
CREATE SCHEMA nexus_approved_service_config_v1;
CREATE SEQUENCE nexus_approved_service_config_v1.revision_seq AS BIGINT NO CYCLE;
CREATE TABLE nexus_approved_service_config_v1.revisions (
 binding_hash BYTEA NOT NULL CHECK(octet_length(binding_hash)=32),
 revision BIGINT NOT NULL CHECK(revision>0),
 source_ref TEXT NOT NULL,
 config_digest BYTEA NOT NULL CHECK(octet_length(config_digest)=32),
 valid_from TIMESTAMPTZ NOT NULL,
 valid_until TIMESTAMPTZ NOT NULL CHECK(valid_until>valid_from),
 approved_at TIMESTAMPTZ NOT NULL CHECK(approved_at<valid_until),
 supersedes_revision BIGINT CHECK(supersedes_revision>0 AND supersedes_revision<revision),
 key_id TEXT NOT NULL, nonce BYTEA NOT NULL CHECK(octet_length(nonce)=12),
 ciphertext BYTEA NOT NULL,
 PRIMARY KEY(binding_hash,revision),
 UNIQUE(source_ref,revision),
 FOREIGN KEY(binding_hash,supersedes_revision)
   REFERENCES nexus_approved_service_config_v1.revisions(binding_hash,revision)
);
CREATE TABLE nexus_approved_service_config_v1.heads (
 binding_hash BYTEA PRIMARY KEY CHECK(octet_length(binding_hash)=32),
 source_ref TEXT UNIQUE NOT NULL,
 revision BIGINT NOT NULL CHECK(revision>0),
 updated_at TIMESTAMPTZ NOT NULL,
 revoked_at TIMESTAMPTZ,
 revocation_ref TEXT,
 CHECK((revoked_at IS NULL)=(revocation_ref IS NULL)),
 FOREIGN KEY(binding_hash,revision)
   REFERENCES nexus_approved_service_config_v1.revisions(binding_hash,revision),
 FOREIGN KEY(source_ref,revision)
   REFERENCES nexus_approved_service_config_v1.revisions(source_ref,revision)
);
CREATE FUNCTION nexus_approved_service_config_v1.immutable_revision() RETURNS trigger
 LANGUAGE plpgsql SET search_path=pg_catalog AS $$
BEGIN
 RAISE EXCEPTION 'Approved service configuration revisions are immutable';
END;
$$;
CREATE TRIGGER immutable_revision BEFORE UPDATE OR DELETE
 ON nexus_approved_service_config_v1.revisions FOR EACH ROW
 EXECUTE FUNCTION nexus_approved_service_config_v1.immutable_revision();
-- The global noncycling sequence gives monotonic, not contiguous, per-scope
-- revisions, including rollback gaps. No reset/restart privileges for runtime.
-- HMAC index via existing operator custody: purpose approved-service-config-v1,
-- ordered [clinic_id,calendar_id,service_id,professional_id,unit_id]. Same cipher
-- purpose/locator; canonical JSON uses sorted keys, compact separators, ASCII
-- escaping, UTF-8, UTC timestamps with six fractional digits and integer values.
-- config_digest covers the COMPLETE canonical encrypted policy+approval payload,
-- excluding only config_digest itself. It is integrity metadata, not a grant.
-- Approval always locks grant FOR SHARE, then policy head; current revisions are
-- immutable. Store explicit supersedes_revision in the NEW immutable row, not
-- by editing old approved content. No automatic fallback to an older head.
-- Protected future revocation must atomically write revoked_at+revocation_ref
-- with independently retained administrative audit evidence; no revocation API
-- or automatic role/session-expiry-to-policy-revocation is provided here.
-- Approval endpoint must have only required SELECT, row-lock privileges,
-- INSERT revisions/heads and narrowly scoped head UPDATE; never UPDATE/DELETE
-- revisions, role mutation, schema ownership or trigger-disable privileges.
-- PostgreSQL FOR SHARE requires appropriate locking privilege: use a reviewed
-- least-privilege deployment mechanism, not blanket role-grant UPDATE access.
-- That ACL design and real PG locking/commit behavior remain unverified.
-- Authentication keys use existing independent AES/HMAC custody, not this DB.
-- No ordinary-operator/headless offer reader or public route is supplied.

-- Revoked heads cannot be replaced by approve(); CAS requires both revocation
-- fields NULL and never clears them. Reactivation requires a separately reviewed
-- explicit protocol with immutable revocation audit; none is supplied here.

