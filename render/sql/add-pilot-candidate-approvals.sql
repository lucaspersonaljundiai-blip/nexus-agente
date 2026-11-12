-- Private migration, never invoked by HTTP runtime or automatically by build.
-- Run only in an authorized administrative session after reviewing the catalog.
BEGIN;
SET LOCAL search_path = pg_catalog;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '30s';
DO $$ BEGIN
 IF current_database() <> 'nexus_whatsapp_inbox_teste' THEN
  RAISE EXCEPTION 'Wrong database for pilot migration';
 END IF;
END; $$;
SELECT pg_advisory_xact_lock(703198121);
CREATE TABLE nexus_identification_v1.candidate_approvals (
 challenge_hash BYTEA PRIMARY KEY REFERENCES nexus_identification_v1.candidates(challenge_hash),
 supervisor_hash BYTEA NOT NULL REFERENCES nexus_identification_v1.supervisors(supervisor_hash),
 approval_hash BYTEA UNIQUE NOT NULL REFERENCES nexus_operator_v1.bootstrap(approval_hash),
 approved_at TIMESTAMPTZ NOT NULL, revoked_at TIMESTAMPTZ
);
CREATE INDEX candidate_approvals_supervisor ON nexus_identification_v1.candidate_approvals(supervisor_hash);

REVOKE ALL ON nexus_identification_v1.candidate_approvals FROM PUBLIC, nexus_pilot_runtime_v1;
COMMIT;

