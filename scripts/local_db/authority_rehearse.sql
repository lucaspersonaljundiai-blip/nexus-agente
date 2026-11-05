\set ON_ERROR_STOP on
BEGIN;
SET LOCAL lock_timeout='2s';
SET LOCAL statement_timeout='15s';
DO $$ BEGIN
IF current_database()<>'nexus_pilot_local' OR current_user<>'postgres' THEN RAISE EXCEPTION 'wrong target'; END IF;
IF EXISTS(SELECT 1 FROM pg_namespace WHERE nspname=ANY(ARRAY['nexus_operator_v1','nexus_oauth_v1','nexus_google_write_oauth_v1','nexus_calendar_policy_v1','nexus_operator_pilot_scope_v1','nexus_service_config_admin_v1','nexus_approved_service_config_v1'])) THEN RAISE EXCEPTION 'authority schemas already present'; END IF; END $$;

CREATE SCHEMA nexus_operator_v1;
CREATE TABLE nexus_operator_v1.login_intents (
 state_hash BYTEA PRIMARY KEY CHECK(octet_length(state_hash)=32),
 browser_hash BYTEA UNIQUE NOT NULL CHECK(octet_length(browser_hash)=32),
 csrf_hash BYTEA NOT NULL CHECK(octet_length(csrf_hash)=32),
 expires_at TIMESTAMPTZ NOT NULL, key_id TEXT NOT NULL,
 nonce BYTEA NOT NULL CHECK(octet_length(nonce)=12), ciphertext BYTEA NOT NULL,
 claimed_at TIMESTAMPTZ, completed_at TIMESTAMPTZ
);
CREATE TABLE nexus_operator_v1.bootstrap (
 approval_hash BYTEA PRIMARY KEY CHECK(octet_length(approval_hash)=32),
 expires_at TIMESTAMPTZ NOT NULL, consumed_at TIMESTAMPTZ,
 key_id TEXT NOT NULL, nonce BYTEA NOT NULL CHECK(octet_length(nonce)=12), ciphertext BYTEA NOT NULL
);
CREATE TABLE nexus_operator_v1.principals (
 subject_hash BYTEA PRIMARY KEY CHECK(octet_length(subject_hash)=32),
 clinic_hash BYTEA UNIQUE NOT NULL CHECK(octet_length(clinic_hash)=32),
 active BOOLEAN NOT NULL, key_id TEXT NOT NULL,
 nonce BYTEA NOT NULL CHECK(octet_length(nonce)=12), ciphertext BYTEA NOT NULL
);
CREATE TABLE nexus_operator_v1.sessions (
 session_hash BYTEA PRIMARY KEY CHECK(octet_length(session_hash)=32),
 subject_hash BYTEA NOT NULL REFERENCES nexus_operator_v1.principals(subject_hash),
 expires_at TIMESTAMPTZ NOT NULL, revoked BOOLEAN NOT NULL DEFAULT FALSE,
 key_id TEXT NOT NULL, nonce BYTEA NOT NULL CHECK(octet_length(nonce)=12), ciphertext BYTEA NOT NULL
);
CREATE TABLE nexus_operator_v1.browser_starts (
 cookie_hash BYTEA PRIMARY KEY CHECK(octet_length(cookie_hash)=32),
 csrf_hash BYTEA NOT NULL CHECK(octet_length(csrf_hash)=32), expires_at TIMESTAMPTZ NOT NULL
);
CREATE TABLE nexus_operator_v1.browser_callbacks (
 browser_hash BYTEA PRIMARY KEY CHECK(octet_length(browser_hash)=32),
 expires_at TIMESTAMPTZ NOT NULL, key_id TEXT NOT NULL,
 nonce BYTEA NOT NULL CHECK(octet_length(nonce)=12), ciphertext BYTEA NOT NULL
);
CREATE INDEX operator_sessions_expiry ON nexus_operator_v1.sessions(expires_at);
CREATE INDEX operator_intents_expiry ON nexus_operator_v1.login_intents(expires_at);
CREATE INDEX operator_callbacks_expiry ON nexus_operator_v1.browser_callbacks(expires_at);
CREATE INDEX operator_starts_expiry ON nexus_operator_v1.browser_starts(expires_at);


CREATE SCHEMA nexus_oauth_v1;
CREATE TABLE nexus_oauth_v1.intents (
 state_hash BYTEA PRIMARY KEY CHECK (octet_length(state_hash)=32),
 context_hash BYTEA NOT NULL CHECK (octet_length(context_hash)=32),
 expires_at TIMESTAMPTZ NOT NULL, key_id TEXT NOT NULL,
 nonce BYTEA NOT NULL CHECK (octet_length(nonce)=12), ciphertext BYTEA NOT NULL
);
CREATE TABLE nexus_oauth_v1.preflight (
 state_hash BYTEA PRIMARY KEY CHECK (octet_length(state_hash)=32),
 claims_hash BYTEA NOT NULL CHECK (octet_length(claims_hash)=32),
 expires_at TIMESTAMPTZ NOT NULL
);
CREATE INDEX intents_expiry ON nexus_oauth_v1.intents(expires_at);
CREATE TABLE nexus_oauth_v1.enrollment_locks (
 binding_hash BYTEA PRIMARY KEY CHECK (octet_length(binding_hash)=32),
 owner_hash BYTEA NOT NULL CHECK (octet_length(owner_hash)=32),
 created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE nexus_oauth_v1.tokens (
 binding_hash BYTEA PRIMARY KEY CHECK (octet_length(binding_hash)=32),
 key_id TEXT NOT NULL, nonce BYTEA NOT NULL CHECK (octet_length(nonce)=12),
 ciphertext BYTEA NOT NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);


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


CREATE SCHEMA nexus_calendar_policy_v1;
CREATE SEQUENCE nexus_calendar_policy_v1.revision_seq AS BIGINT NO CYCLE;
CREATE TABLE nexus_calendar_policy_v1.policies (
 binding_hash BYTEA PRIMARY KEY CHECK (octet_length(binding_hash)=32),
 revision BIGINT NOT NULL CHECK (revision > 0),
 valid_until TIMESTAMPTZ NOT NULL,
 read_authorized BOOLEAN NOT NULL DEFAULT FALSE,
 clinic_consented BOOLEAN NOT NULL DEFAULT FALSE,
 paused BOOLEAN NOT NULL DEFAULT TRUE,
 revoked BOOLEAN NOT NULL DEFAULT TRUE,
 key_id TEXT NOT NULL,
 nonce BYTEA NOT NULL CHECK (octet_length(nonce)=12),
 ciphertext BYTEA NOT NULL
);
CREATE FUNCTION nexus_calendar_policy_v1.bump_revision() RETURNS trigger
 LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
 NEW.revision := nextval('nexus_calendar_policy_v1.revision_seq'::regclass);
 RETURN NEW;
END;
$$;
CREATE TRIGGER policy_revision BEFORE INSERT OR UPDATE
 ON nexus_calendar_policy_v1.policies FOR EACH ROW
 EXECUTE FUNCTION nexus_calendar_policy_v1.bump_revision();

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

DO $$ DECLARE t record; BEGIN
FOR t IN SELECT schemaname,tablename FROM pg_tables WHERE schemaname=ANY(ARRAY['nexus_operator_v1','nexus_oauth_v1','nexus_google_write_oauth_v1','nexus_calendar_policy_v1','nexus_operator_pilot_scope_v1','nexus_service_config_admin_v1','nexus_approved_service_config_v1']) LOOP
EXECUTE format('ALTER TABLE %I.%I ENABLE ROW LEVEL SECURITY',t.schemaname,t.tablename);
EXECUTE format('ALTER TABLE %I.%I FORCE ROW LEVEL SECURITY',t.schemaname,t.tablename);
EXECUTE format('REVOKE ALL ON %I.%I FROM PUBLIC,nexus_pilot_runtime_v1',t.schemaname,t.tablename);
END LOOP; END $$;
REVOKE ALL ON SCHEMA nexus_operator_v1 FROM PUBLIC,nexus_pilot_runtime_v1;
REVOKE ALL ON SCHEMA nexus_oauth_v1 FROM PUBLIC,nexus_pilot_runtime_v1;
REVOKE ALL ON SCHEMA nexus_google_write_oauth_v1 FROM PUBLIC,nexus_pilot_runtime_v1;
REVOKE ALL ON SCHEMA nexus_calendar_policy_v1 FROM PUBLIC,nexus_pilot_runtime_v1;
REVOKE ALL ON SCHEMA nexus_operator_pilot_scope_v1 FROM PUBLIC,nexus_pilot_runtime_v1;
REVOKE ALL ON SCHEMA nexus_service_config_admin_v1 FROM PUBLIC,nexus_pilot_runtime_v1;
REVOKE ALL ON SCHEMA nexus_approved_service_config_v1 FROM PUBLIC,nexus_pilot_runtime_v1;

ROLLBACK;
