-- Explicit proposal only; no authorization rows, users or privilege grants.
-- Apply after test_participant_create_v1.sql. Trusted owner provisions exact
-- principal/participant/sender grants separately after specific approval.
-- All grant writers/revokers MUST take the shared clinic/professional lock first.
-- Provisioner: SELECT grants; INSERT roster/revisions; UPDATE roster only.
-- Execution runtime: SELECT roster/history only. Neither role owns schema/tables
-- or can mutate grants; neither can UPDATE/DELETE history. No PUBLIC privileges.
BEGIN;
CREATE SCHEMA nexus_test_participant_admin_v1;
REVOKE ALL ON SCHEMA nexus_test_participant_admin_v1 FROM PUBLIC;
CREATE TABLE nexus_test_participant_admin_v1.grants (
 database_oid BIGINT NOT NULL CHECK(database_oid BETWEEN 1 AND 4294967295),
 role_oid BIGINT NOT NULL CHECK(role_oid BETWEEN 1 AND 4294967295),
 clinic_id TEXT NOT NULL, professional_id TEXT NOT NULL,
 participant_ref TEXT NOT NULL, sender_ref TEXT NOT NULL, channel_id TEXT NOT NULL,
 grant_ref TEXT NOT NULL UNIQUE, revision BIGINT NOT NULL CHECK(revision>0),
 scope TEXT NOT NULL CHECK(scope='test_participant_admin'),
 valid_from TIMESTAMPTZ NOT NULL, valid_until TIMESTAMPTZ NOT NULL,
 revoked BOOLEAN NOT NULL DEFAULT TRUE,
 CHECK(valid_until>valid_from),
 PRIMARY KEY(database_oid,role_oid,clinic_id,professional_id,participant_ref,sender_ref,channel_id)
);
CREATE TABLE nexus_test_participant_admin_v1.roster_revisions (
 roster_id TEXT NOT NULL REFERENCES nexus_test_create_roster(roster_id),
 revision BIGINT NOT NULL CHECK(revision>0),
 configuration TEXT NOT NULL CHECK(octet_length(configuration) BETWEEN 1 AND 32768),
 configuration_sha256 TEXT NOT NULL CHECK(configuration_sha256 ~ '^[0-9a-f]{64}$'),
 grant_ref TEXT NOT NULL, grant_revision BIGINT NOT NULL CHECK(grant_revision>0),
 database_oid BIGINT NOT NULL, role_oid BIGINT NOT NULL, recorded_at TIMESTAMPTZ NOT NULL,
 PRIMARY KEY(roster_id,revision)
);
REVOKE ALL ON ALL TABLES IN SCHEMA nexus_test_participant_admin_v1 FROM PUBLIC;
COMMIT;
