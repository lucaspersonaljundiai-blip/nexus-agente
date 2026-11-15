-- PROPOSAL ONLY. Requires separate owner authorization for permanent empty test structure.
-- No ACL/RLS migration, pilot window, policy flag or actual approval is created.
-- CURRENT TEST TARGET installation proposal: explicit COMMIT of empty structure; no approval/grant/START.
\set ON_ERROR_STOP on
BEGIN;
SET LOCAL lock_timeout='2s';
SET LOCAL statement_timeout='10s';
SET LOCAL search_path=pg_catalog,public;
SELECT current_database()='nexus_whatsapp_inbox_teste'
 AND current_user='nexus_inbox_teste' AND session_user=current_user
 AND COALESCE((SELECT ssl FROM pg_catalog.pg_stat_ssl WHERE pid=pg_backend_pid()),false)
 AND current_setting('server_version_num')::int BETWEEN 180000 AND 189999
 AND EXISTS(SELECT 1 FROM pg_roles WHERE rolname=current_user AND NOT rolsuper AND NOT rolbypassrls)
 AND EXISTS(SELECT 1 FROM pg_roles WHERE rolname='nexus_pilot_runtime_v1' AND NOT rolsuper AND NOT rolbypassrls AND NOT rolcreatedb AND NOT rolcreaterole)
 AND NOT pg_has_role('nexus_pilot_runtime_v1',current_user,'MEMBER')
 AND NOT EXISTS(SELECT 1 FROM pg_roles WHERE (rolsuper OR rolbypassrls) AND pg_has_role('nexus_pilot_runtime_v1',oid,'MEMBER'))
 AND EXISTS(SELECT 1 FROM pg_namespace WHERE nspname='nexus_pilot_refresh_v1' AND nspowner=(SELECT oid FROM pg_roles WHERE rolname=current_user))
 AND NOT has_schema_privilege('nexus_pilot_runtime_v1','nexus_pilot_refresh_v1','CREATE')
 AND to_regclass('nexus_pilot_refresh_v1.private_approvals') IS NULL
 AND to_regprocedure('nexus_pilot_refresh_v1.keep_execution_claim()') IS NULL
 AND to_regprocedure('nexus_pilot_refresh_v1.deny_execution_claim_truncate()') IS NULL
 AS private_structure_target_guard \gset
\if :private_structure_target_guard
\else
ROLLBACK;
SELECT 1/0 AS review_guard_failed;
\endif

SET LOCAL transaction_timeout='30s';
SELECT pg_try_advisory_xact_lock(hashtextextended('nexus-empty-private-structure-20261114',0))
 AND NOT EXISTS(SELECT 1 FROM public.nexus_family_pilot_window WHERE opens_at<clock_timestamp()+INTERVAL '30 seconds' AND closes_at>clock_timestamp())
 AND COALESCE((SELECT bool_and(create_authorized IS FALSE AND refresh_authorized IS FALSE AND cancel_authorized IS FALSE AND reschedule_authorized IS FALSE) FROM nexus_google_write_policy_v1.policies),true)
 AS private_install_quiet_guard \gset
\if :private_install_quiet_guard
\else
\echo PRIVATE_STRUCTURE_INSTALL_REQUIRES_QUIET_TEST
ROLLBACK;
SELECT 1/0 AS private_install_requires_quiet_test;
\endif
-- Pinned source: private_maintenance/private_approvals_REVIEW_ONLY.sql SHA256 c2190b012dbbb4e9f52208d22c3b202912a15603377e85cfd3978a4054fd6cb7
-- REVIEW ONLY: no approval records, grants, or production execution.

CREATE TABLE nexus_pilot_refresh_v1.private_approvals (
 group_id BYTEA NOT NULL CHECK(octet_length(group_id)=32),
 run_id TEXT NOT NULL,
 custodian_nonce TEXT NOT NULL CHECK(custodian_nonce ~ '^[0-9a-f]{64}$'),
 reference TEXT NOT NULL,
 policy_binding_hash BYTEA NOT NULL CHECK(octet_length(policy_binding_hash)=32),
 read_binding_hash BYTEA NOT NULL CHECK(octet_length(read_binding_hash)=32),
 write_binding_hash BYTEA NOT NULL CHECK(octet_length(write_binding_hash)=32),
 valid_from TIMESTAMPTZ NOT NULL,
 approved_until TIMESTAMPTZ NOT NULL,
 run_opens_at TIMESTAMPTZ NOT NULL,
 run_closes_at TIMESTAMPTZ NOT NULL,
 read_authorized BOOLEAN NOT NULL DEFAULT FALSE,
 write_authorized BOOLEAN NOT NULL DEFAULT FALSE,
 revoked BOOLEAN NOT NULL DEFAULT FALSE,
 source_ref TEXT NOT NULL, config_revision BIGINT NOT NULL, config_digest TEXT NOT NULL,
 approved_by TEXT NOT NULL,
 code_hash TEXT NOT NULL CHECK(code_hash ~ '^[0-9a-f]{64}$'),
 deployment_ref TEXT NOT NULL,
 minimum_policy_revision BIGINT NOT NULL CHECK(minimum_policy_revision>0),
 scope_revision BIGINT NOT NULL CHECK(scope_revision>0),
 policy_ref TEXT NOT NULL, consent_ref TEXT NOT NULL,
 authority_valid_until TIMESTAMPTZ NOT NULL,
 PRIMARY KEY(group_id,run_id,custodian_nonce),
 CHECK(group_id=read_binding_hash),
 CHECK(authority_valid_until>run_closes_at+INTERVAL '60 seconds' AND authority_valid_until<=run_closes_at+INTERVAL '120 seconds'),
 CHECK(run_closes_at=run_opens_at+INTERVAL '2 hours'),
 CHECK(valid_from>=run_opens_at-INTERVAL '15 minutes' AND valid_from<approved_until AND approved_until=run_closes_at)
);
-- Owner/private custody is checked at runtime. No INSERT or GRANT here.


-- Pinned source: private_maintenance/private_execution_once_REVIEW_ONLY.sql SHA256 19fd5ada7697a9bbff3e06cc6bfcfc7e717fd99bb83de11d14edcccfc7a20a3c
-- REVIEW ONLY; separately reviewed code requires this schema. Not applied.
-- Existing protected private approval owner; no GRANT/approval/claim issued here.

ALTER TABLE nexus_pilot_refresh_v1.private_approvals
 ADD COLUMN execution_claim_nonce TEXT,
 ADD COLUMN execution_claimed_at TIMESTAMPTZ,
 ADD CONSTRAINT private_execution_claim_shape CHECK (
   (execution_claim_nonce IS NULL AND execution_claimed_at IS NULL) OR
   (execution_claim_nonce IS NOT NULL AND execution_claim_nonce ~ '^[0-9a-f]{64}$' AND execution_claimed_at IS NOT NULL));
CREATE FUNCTION nexus_pilot_refresh_v1.keep_execution_claim() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
 IF OLD.execution_claim_nonce IS NOT NULL THEN
   IF TG_OP='DELETE' THEN RAISE EXCEPTION 'Consumed private execution retained'; END IF;
   IF (NEW.group_id,NEW.run_id,NEW.custodian_nonce,NEW.execution_claim_nonce,NEW.execution_claimed_at)
       IS DISTINCT FROM (OLD.group_id,OLD.run_id,OLD.custodian_nonce,OLD.execution_claim_nonce,OLD.execution_claimed_at) THEN
     RAISE EXCEPTION 'Private execution claim is write-once';
   END IF;
 END IF;
 IF TG_OP='DELETE' THEN RETURN OLD; END IF;
 RETURN NEW;
END;
$$;
CREATE TRIGGER private_execution_claim_write_once
 BEFORE UPDATE OR DELETE ON nexus_pilot_refresh_v1.private_approvals
 FOR EACH ROW EXECUTE FUNCTION nexus_pilot_refresh_v1.keep_execution_claim();
-- Runtime has no private approval privileges; owner/principal/ACL checks remain.
-- No TTL, reset, reap, unclaim or automatic retry. Runtime code never applies this DDL.
CREATE FUNCTION nexus_pilot_refresh_v1.deny_execution_claim_truncate() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
 RAISE EXCEPTION 'Private execution approval history cannot be truncated';
END;
$$;
CREATE TRIGGER private_execution_claim_no_truncate
 BEFORE TRUNCATE ON nexus_pilot_refresh_v1.private_approvals
 FOR EACH STATEMENT EXECUTE FUNCTION nexus_pilot_refresh_v1.deny_execution_claim_truncate();


-- Refuse inherited/default/PUBLIC runtime access. Never REVOKE existing access.
SELECT (SELECT count(*)=0 FROM nexus_pilot_refresh_v1.private_approvals)
 AND NOT has_table_privilege('nexus_pilot_runtime_v1','nexus_pilot_refresh_v1.private_approvals','SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
 AND NOT has_any_column_privilege('nexus_pilot_runtime_v1','nexus_pilot_refresh_v1.private_approvals','SELECT,INSERT,UPDATE,REFERENCES')
 AND (SELECT relowner=(SELECT oid FROM pg_roles WHERE rolname=current_user) AND NOT relrowsecurity AND NOT relforcerowsecurity FROM pg_class WHERE oid='nexus_pilot_refresh_v1.private_approvals'::regclass)
 AND (SELECT count(*)=2 AND bool_and(tgenabled='O') FROM pg_trigger WHERE tgrelid='nexus_pilot_refresh_v1.private_approvals'::regclass AND NOT tgisinternal)
 AS private_structure_postimage_guard \gset
\if :private_structure_postimage_guard
\else
ROLLBACK;
SELECT 1/0 AS review_guard_failed;
\endif
COMMIT;
-- A separate read-only transaction verifies persisted structure; never inserts approval.
BEGIN READ ONLY;
SET LOCAL search_path=pg_catalog;
SELECT current_database()='nexus_whatsapp_inbox_teste' AND current_user='nexus_inbox_teste'
 AND session_user=current_user AND current_setting('transaction_read_only')='on'
 AND COALESCE((SELECT ssl FROM pg_catalog.pg_stat_ssl WHERE pid=pg_backend_pid()),false)
 AS private_install_verify_identity \gset
\if :private_install_verify_identity
\else
ROLLBACK;
SELECT 1/0 AS private_install_verify_failed;
\endif
SELECT (SELECT count(*)=0 FROM nexus_pilot_refresh_v1.private_approvals)
 AND NOT has_table_privilege('nexus_pilot_runtime_v1','nexus_pilot_refresh_v1.private_approvals','SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
 AND NOT has_any_column_privilege('nexus_pilot_runtime_v1','nexus_pilot_refresh_v1.private_approvals','SELECT,INSERT,UPDATE,REFERENCES')
 AND (SELECT relowner=(SELECT oid FROM pg_roles WHERE rolname=current_user) AND NOT relrowsecurity AND NOT relforcerowsecurity FROM pg_class WHERE oid='nexus_pilot_refresh_v1.private_approvals'::regclass)
 AND (SELECT count(*)=2 AND bool_and(tgenabled='O') FROM pg_trigger WHERE tgrelid='nexus_pilot_refresh_v1.private_approvals'::regclass AND NOT tgisinternal)
 AS private_structure_postimage_guard \gset
\if :private_structure_postimage_guard
\else
ROLLBACK;
SELECT 1/0 AS private_install_verify_failed;
\endif
ROLLBACK;
\echo CONNECTED_EMPTY_PRIVATE_STRUCTURE_COMMITTED_VERIFIED
