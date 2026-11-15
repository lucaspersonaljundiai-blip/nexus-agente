-- AUTHORIZATION REQUIRED BEFORE CONNECTED USE. Never COMMIT; never pilot approval.
-- Synthetic scope exists only inside this rolled-back transaction. No approval rows.
-- Source hashes: {"CURRENT_TARGET_ACL_RLS_REVIEW_ONLY.sql": "07ce1c89048279a31fceb07f31416e6faa3a58ff5615bdab4e476b9586f9758c", "CURRENT_TARGET_PRIVATE_STRUCTURE_REVIEW_ONLY.sql": "4d8572db8b5c4ac77ca4612f6f119fae9ad3aad206b0bb6e84dc6c267ca30ca4"}
\set ON_ERROR_STOP on
BEGIN;
SELECT 'nexus-piloto'::text AS approved_clinic_id,
 'schema-rehearsal-20261114'::text AS approved_run_id,
 'ab388c9fc622bbe8462f3b31569325d99dee200ed9c8f84ec58fc0621524da12'::text AS approved_group_hex \gset
-- CURRENT TEST TARGET; REVIEW ONLY. Default ROLLBACK. No approval/grant/START.
\set ON_ERROR_STOP on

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
-- Protect the entire remaining transaction lifetime, before acquiring table locks.
SELECT clock_timestamp()+INTERVAL '30 seconds' AS rehearsal_lock_deadline \gset
SELECT NOT EXISTS(SELECT 1 FROM public.nexus_family_pilot_window
 WHERE opens_at<:'rehearsal_lock_deadline'::timestamptz AND closes_at>clock_timestamp())
 AND COALESCE((SELECT bool_and(create_authorized IS FALSE AND refresh_authorized IS FALSE AND cancel_authorized IS FALSE AND reschedule_authorized IS FALSE) FROM nexus_google_write_policy_v1.policies),true)
 AS rehearsal_prelock_quiet_guard \gset
\if :rehearsal_prelock_quiet_guard
\else
\echo CONNECTED_REHEARSAL_REQUIRES_INACTIVE_TEST
\echo CONNECTED_REHEARSAL_PRELOCK_WINDOW_REFUSED
ROLLBACK;
SELECT 1/0 AS rehearsal_prelock_window_overlap;
\endif
SELECT pg_try_advisory_xact_lock(hashtextextended('nexus-connected-acl-rehearsal-20261114',0)) AS rehearsal_lock_ok \gset
\if :rehearsal_lock_ok
\else
ROLLBACK;
SELECT 1/0 AS rehearsal_busy;
\endif
LOCK TABLE morpheus_changes_v1.applied_events,morpheus_changes_v1.bookings,morpheus_changes_v1.operations,nexus_google_write_policy_v1.policies,nexus_pilot_refresh_v1.fences,nexus_pilot_refresh_v1.operations,public.nexus_family_calendar_writes,public.nexus_family_cancel_confirmations,public.nexus_family_pilot_audit,public.nexus_family_pilot_events,public.nexus_family_pilot_meta_statuses,public.nexus_family_pilot_window,public.nexus_family_pilot_window_history,public.trinity_test_booking_claim IN ACCESS EXCLUSIVE MODE NOWAIT;
-- Canonical deparser context; identical before/after rollback.
SET LOCAL search_path=pg_catalog;
WITH tables AS (
 SELECT c.oid,n.nspname,c.relname,c.relowner,c.relacl::text,c.relrowsecurity,c.relforcerowsecurity
 FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
 WHERE n.nspname IN ('public','morpheus_changes_v1','nexus_pilot_refresh_v1','nexus_google_write_policy_v1') AND c.relkind IN ('r','p','S','v')
), summary AS (
 SELECT jsonb_build_object(
 'relations',(SELECT jsonb_agg(to_jsonb(t) ORDER BY nspname,relname) FROM tables t),
 'columns',(SELECT jsonb_agg(jsonb_build_array(a.attrelid,a.attnum,a.attname,a.atttypid,a.atttypmod,a.attnotnull,a.attacl::text,d.adbin::text) ORDER BY a.attrelid,a.attnum) FROM pg_attribute a JOIN tables t ON t.oid=a.attrelid LEFT JOIN pg_attrdef d ON d.adrelid=a.attrelid AND d.adnum=a.attnum WHERE a.attnum>0 AND NOT a.attisdropped),
 'constraints',(SELECT jsonb_agg(jsonb_build_array(c.conrelid,c.conname,c.contype,pg_get_constraintdef(c.oid)) ORDER BY c.conrelid,c.conname) FROM pg_constraint c JOIN tables t ON t.oid=c.conrelid),
 'policies',(SELECT jsonb_agg(jsonb_build_array(p.polrelid,p.polname,p.polcmd,p.polpermissive,p.polroles,p.polqual::text,p.polwithcheck::text) ORDER BY p.polrelid,p.polname) FROM pg_policy p JOIN tables t ON t.oid=p.polrelid),
 'functions',(SELECT jsonb_agg(jsonb_build_array(p.oid,p.proname,p.proowner,p.proacl::text,p.prosrc) ORDER BY p.oid) FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace WHERE n.nspname IN ('public','morpheus_changes_v1','nexus_pilot_refresh_v1','nexus_google_write_policy_v1')),
 'defaults',(SELECT jsonb_agg(jsonb_build_array(d.defaclrole,d.defaclnamespace,d.defaclobjtype,d.defaclacl::text) ORDER BY d.defaclrole,d.defaclnamespace,d.defaclobjtype) FROM pg_default_acl d JOIN pg_namespace n ON n.oid=d.defaclnamespace WHERE n.nspname IN ('public','morpheus_changes_v1','nexus_pilot_refresh_v1','nexus_google_write_policy_v1'))
 ) AS value
) SELECT md5(value::text) AS before_catalog_hash FROM summary \gset
SELECT NOT EXISTS(SELECT 1 FROM public.nexus_family_pilot_window WHERE opens_at<:'rehearsal_lock_deadline'::timestamptz AND closes_at>clock_timestamp())
 AND COALESCE((SELECT bool_and(create_authorized IS FALSE AND refresh_authorized IS FALSE AND cancel_authorized IS FALSE AND reschedule_authorized IS FALSE) FROM nexus_google_write_policy_v1.policies),true)
 AS rehearsal_quiet_guard \gset
\if :rehearsal_quiet_guard
\else
\echo CONNECTED_REHEARSAL_REQUIRES_INACTIVE_TEST
ROLLBACK;
SELECT 1/0 AS rehearsal_requires_inactive_test;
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


-- CURRENT TARGET PROPOSAL ONLY: no execution/START approval. Default ROLLBACK.
-- REVIEW ONLY, NOT EXECUTED. psql parameters must be explicitly approved.
-- No DSN/secret values. Runtime role cannot set these bindings from an HTTP/GUC input.
-- Required psql variables: approved_clinic_id, approved_run_id, approved_group_hex.
\set ON_ERROR_STOP on
\if :{?approved_clinic_id}
\else
SELECT 1/0 AS review_guard_failed; -- ON_ERROR_STOP makes failure nonzero
\endif
\if :{?approved_run_id}
\else
SELECT 1/0 AS review_guard_failed; -- ON_ERROR_STOP makes failure nonzero
\endif
\if :{?approved_group_hex}
\else
SELECT 1/0 AS review_guard_failed; -- ON_ERROR_STOP makes failure nonzero
\endif

SET LOCAL lock_timeout='2s';
SET LOCAL statement_timeout='10s';
SET LOCAL search_path=pg_catalog,public;
SELECT current_database()='nexus_whatsapp_inbox_teste'
 AND current_user='nexus_inbox_teste' AND session_user=current_user
 AND (SELECT ssl FROM pg_catalog.pg_stat_ssl WHERE pid=pg_backend_pid())
 AND :'approved_clinic_id'='nexus-piloto'
 AND length(:'approved_run_id') BETWEEN 1 AND 250
 AND :'approved_group_hex' ~ '^[0-9a-f]{64}$' AS approved_target_guard \gset
\if :approved_target_guard
\else
ROLLBACK;
SELECT 1/0 AS review_guard_failed; -- ON_ERROR_STOP makes failure nonzero
\endif
-- Abort on policy/ownership drift; do not replace or OR-expand a preexisting policy.
SELECT NOT EXISTS (
 SELECT 1 FROM pg_catalog.pg_policy p JOIN pg_catalog.pg_class c ON c.oid=p.polrelid
 JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
 WHERE (n.nspname||'.'||c.relname) IN
 ('morpheus_changes_v1.bookings','morpheus_changes_v1.operations','morpheus_changes_v1.applied_events',
 'public.trinity_test_booking_claim','public.nexus_family_cancel_confirmations',
 'public.nexus_family_pilot_window_history','nexus_pilot_refresh_v1.fences','nexus_pilot_refresh_v1.operations'))
 AND (SELECT count(*)=8 AND bool_and(c.relowner=(SELECT oid FROM pg_catalog.pg_roles WHERE rolname=current_user)
 AND NOT c.relrowsecurity AND NOT c.relforcerowsecurity)
 FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
 WHERE (n.nspname||'.'||c.relname) IN
 ('morpheus_changes_v1.bookings','morpheus_changes_v1.operations','morpheus_changes_v1.applied_events',
 'public.trinity_test_booking_claim','public.nexus_family_cancel_confirmations',
 'public.nexus_family_pilot_window_history','nexus_pilot_refresh_v1.fences','nexus_pilot_refresh_v1.operations'))
 AND EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname='nexus_pilot_runtime_v1'
 AND NOT rolsuper AND NOT rolbypassrls AND NOT rolcreaterole AND NOT rolcreatedb)
 AND NOT pg_has_role('nexus_pilot_runtime_v1','nexus_inbox_teste','MEMBER')
 AND NOT has_table_privilege('nexus_pilot_runtime_v1','nexus_pilot_refresh_v1.private_approvals',
 'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
 AND NOT has_any_column_privilege('nexus_pilot_runtime_v1','nexus_pilot_refresh_v1.private_approvals',
 'SELECT,INSERT,UPDATE,REFERENCES') AS scope_preimage_guard \gset
\if :scope_preimage_guard
\else
ROLLBACK;
SELECT 1/0 AS review_guard_failed; -- ON_ERROR_STOP makes failure nonzero
\endif
-- Additional current-target SELECTs require their own clinic isolation.
SELECT (SELECT count(*)=2 AND bool_and(c.relowner=(SELECT oid FROM pg_roles WHERE rolname=current_user)
 AND NOT c.relrowsecurity AND NOT c.relforcerowsecurity)
 FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
 WHERE n.nspname='public' AND c.relname IN ('nexus_family_pilot_meta_statuses','nexus_family_pilot_audit'))
 AND NOT EXISTS (SELECT 1 FROM pg_policy p JOIN pg_class c ON c.oid=p.polrelid
 JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='public'
 AND c.relname IN ('nexus_family_pilot_meta_statuses','nexus_family_pilot_audit'))
 AS current_supplement_preimage_guard \gset
\if :current_supplement_preimage_guard
\else
ROLLBACK;
SELECT 1/0 AS review_guard_failed;
\endif
-- Requires the six structural migrations, owner custody verified separately.
-- Must not replace existing policies or reuse a different run silently.
GRANT INSERT (clinic,booking,calendar,professional,unit,event,starts,ends,etag,active,pending,revision,occupancy_version,service_id,buffer_before_seconds,buffer_after_seconds,buffer_policy_revision,buffer_policy_digest,occupancy_digest,origin_claim_reference) ON morpheus_changes_v1.bookings TO nexus_pilot_runtime_v1;
GRANT UPDATE (pending,active,revision,starts,ends,service_id,buffer_before_seconds,buffer_after_seconds,buffer_policy_revision,buffer_policy_digest,etag,occupancy_digest) ON morpheus_changes_v1.bookings TO nexus_pilot_runtime_v1;
GRANT INSERT (clinic,operation_id,booking,calendar,professional,unit,operation,fingerprint,starts,ends,state,occupancy_version,source_booking_revision,source_occupancy_digest,source_starts,source_ends,source_service_id,source_buffer_before_seconds,source_buffer_after_seconds,source_buffer_policy_revision,source_buffer_policy_digest,target_service_id,target_buffer_before_seconds,target_buffer_after_seconds,target_buffer_policy_revision,target_buffer_policy_digest,target_occupancy_digest,confirmation_reference,confirmation_digest,occupancy_fingerprint) ON morpheus_changes_v1.operations TO nexus_pilot_runtime_v1;
GRANT UPDATE (state) ON morpheus_changes_v1.operations TO nexus_pilot_runtime_v1;
GRANT INSERT (clinic,operation_id,booking,revision,event,resulting_etag,source_booking_revision,source_occupancy_digest,result_occupancy_digest,occupancy_fingerprint) ON morpheus_changes_v1.applied_events TO nexus_pilot_runtime_v1;
GRANT UPDATE (occupancy_state,occupancy_revision,occupancy_release_json) ON public.trinity_test_booking_claim TO nexus_pilot_runtime_v1;
GRANT INSERT (clinic_id,contact_digest,challenge,snapshot_json,requested_event,expires_at) ON public.nexus_family_cancel_confirmations TO nexus_pilot_runtime_v1;
GRANT UPDATE (challenge,snapshot_json,requested_event,expires_at,confirmation_event,confirmation_digest,operation_id) ON public.nexus_family_cancel_confirmations TO nexus_pilot_runtime_v1;
GRANT SELECT,DELETE ON public.nexus_family_cancel_confirmations TO nexus_pilot_runtime_v1;
GRANT SELECT ON public.nexus_family_pilot_window_history TO nexus_pilot_runtime_v1;
GRANT USAGE ON SCHEMA nexus_pilot_refresh_v1 TO nexus_pilot_runtime_v1;
GRANT SELECT ON nexus_pilot_refresh_v1.fences TO nexus_pilot_runtime_v1;
GRANT UPDATE (lock_anchor) ON nexus_pilot_refresh_v1.fences TO nexus_pilot_runtime_v1;
GRANT SELECT,DELETE ON nexus_pilot_refresh_v1.operations TO nexus_pilot_runtime_v1;
GRANT INSERT (group_id,operation_id,generation,kind,started_at)
 ON nexus_pilot_refresh_v1.operations TO nexus_pilot_runtime_v1;
-- Deliberately NO runtime GRANT of any kind on private_approvals;
-- no UPDATE or DELETE on applied_events; no policy/vault/authority grants.
ALTER TABLE morpheus_changes_v1.bookings ENABLE ROW LEVEL SECURITY;
CREATE POLICY pilot_runtime_clinic_read ON morpheus_changes_v1.bookings FOR SELECT TO nexus_pilot_runtime_v1 USING (clinic=:'approved_clinic_id');
CREATE POLICY pilot_runtime_clinic_insert ON morpheus_changes_v1.bookings FOR INSERT TO nexus_pilot_runtime_v1
 WITH CHECK (clinic=:'approved_clinic_id');
CREATE POLICY pilot_runtime_clinic_update ON morpheus_changes_v1.bookings FOR UPDATE TO nexus_pilot_runtime_v1
 USING (clinic=:'approved_clinic_id') WITH CHECK (clinic=:'approved_clinic_id');
ALTER TABLE morpheus_changes_v1.operations ENABLE ROW LEVEL SECURITY;
CREATE POLICY pilot_runtime_clinic_read ON morpheus_changes_v1.operations FOR SELECT TO nexus_pilot_runtime_v1 USING (clinic=:'approved_clinic_id');
CREATE POLICY pilot_runtime_clinic_insert ON morpheus_changes_v1.operations FOR INSERT TO nexus_pilot_runtime_v1
 WITH CHECK (clinic=:'approved_clinic_id');
CREATE POLICY pilot_runtime_clinic_update ON morpheus_changes_v1.operations FOR UPDATE TO nexus_pilot_runtime_v1
 USING (clinic=:'approved_clinic_id') WITH CHECK (clinic=:'approved_clinic_id');
ALTER TABLE morpheus_changes_v1.applied_events ENABLE ROW LEVEL SECURITY;
CREATE POLICY pilot_runtime_clinic_read ON morpheus_changes_v1.applied_events FOR SELECT TO nexus_pilot_runtime_v1 USING (clinic=:'approved_clinic_id');
CREATE POLICY pilot_runtime_clinic_insert ON morpheus_changes_v1.applied_events FOR INSERT TO nexus_pilot_runtime_v1
 WITH CHECK (clinic=:'approved_clinic_id');
ALTER TABLE public.trinity_test_booking_claim ENABLE ROW LEVEL SECURITY;
CREATE POLICY pilot_runtime_clinic_read ON public.trinity_test_booking_claim FOR SELECT TO nexus_pilot_runtime_v1 USING (clinic_id=:'approved_clinic_id');
CREATE POLICY pilot_runtime_clinic_insert ON public.trinity_test_booking_claim FOR INSERT TO nexus_pilot_runtime_v1
 WITH CHECK (clinic_id=:'approved_clinic_id');
CREATE POLICY pilot_runtime_clinic_update ON public.trinity_test_booking_claim FOR UPDATE TO nexus_pilot_runtime_v1
 USING (clinic_id=:'approved_clinic_id') WITH CHECK (clinic_id=:'approved_clinic_id');
ALTER TABLE nexus_pilot_refresh_v1.fences ENABLE ROW LEVEL SECURITY;
CREATE POLICY pilot_runtime_fence_read ON nexus_pilot_refresh_v1.fences FOR SELECT TO nexus_pilot_runtime_v1 USING (clinic_id=:'approved_clinic_id' AND run_id=:'approved_run_id' AND group_id=decode(:'approved_group_hex','hex'));
CREATE POLICY pilot_runtime_fence_lock ON nexus_pilot_refresh_v1.fences FOR UPDATE TO nexus_pilot_runtime_v1
 USING (clinic_id=:'approved_clinic_id' AND run_id=:'approved_run_id' AND group_id=decode(:'approved_group_hex','hex')) WITH CHECK (clinic_id=:'approved_clinic_id' AND run_id=:'approved_run_id' AND group_id=decode(:'approved_group_hex','hex') AND lock_anchor IS TRUE);
ALTER TABLE nexus_pilot_refresh_v1.operations ENABLE ROW LEVEL SECURITY;
CREATE POLICY pilot_runtime_lease_select ON nexus_pilot_refresh_v1.operations FOR SELECT TO nexus_pilot_runtime_v1 USING (group_id=decode(:'approved_group_hex','hex') AND EXISTS (SELECT 1 FROM nexus_pilot_refresh_v1.fences f WHERE f.group_id=operations.group_id AND f.clinic_id=:'approved_clinic_id' AND f.run_id=:'approved_run_id'));
CREATE POLICY pilot_runtime_lease_delete ON nexus_pilot_refresh_v1.operations FOR DELETE TO nexus_pilot_runtime_v1 USING (group_id=decode(:'approved_group_hex','hex') AND EXISTS (SELECT 1 FROM nexus_pilot_refresh_v1.fences f WHERE f.group_id=operations.group_id AND f.clinic_id=:'approved_clinic_id' AND f.run_id=:'approved_run_id'));
CREATE POLICY pilot_runtime_lease_insert ON nexus_pilot_refresh_v1.operations FOR INSERT TO nexus_pilot_runtime_v1
 WITH CHECK (group_id=decode(:'approved_group_hex','hex') AND EXISTS (
 SELECT 1 FROM nexus_pilot_refresh_v1.fences f JOIN public.nexus_family_pilot_window w
 ON w.clinic_id=f.clinic_id AND w.active_run_id=f.run_id
 WHERE f.group_id=operations.group_id AND f.clinic_id=:'approved_clinic_id'
 AND f.run_id=:'approved_run_id' AND f.generation=operations.generation
 AND f.state='RUNNING' AND f.read_refresh_authorized AND f.write_refresh_authorized
 AND clock_timestamp()<f.refresh_ready_until AND clock_timestamp()<f.authority_until
 AND clock_timestamp()>=w.opens_at-INTERVAL '15 minutes'
 AND clock_timestamp()<w.closes_at));
-- DELETE remains allowed during DRAINING/after close for genuine completion;
-- no TTL/reaping/unknown cleanup. Scope cannot cross the pinned group/run.
ALTER TABLE public.nexus_family_pilot_window_history ENABLE ROW LEVEL SECURITY;
CREATE POLICY pilot_runtime_history_read ON public.nexus_family_pilot_window_history FOR SELECT TO nexus_pilot_runtime_v1
 USING (clinic_id=:'approved_clinic_id' AND run_id=:'approved_run_id');
ALTER TABLE public.nexus_family_cancel_confirmations ENABLE ROW LEVEL SECURITY;
CREATE POLICY pilot_runtime_cancel_run ON public.nexus_family_cancel_confirmations FOR ALL TO nexus_pilot_runtime_v1
 USING (clinic_id=:'approved_clinic_id' AND snapshot_json::jsonb->'run'->>'run_id'=:'approved_run_id')
 WITH CHECK (clinic_id=:'approved_clinic_id' AND snapshot_json::jsonb->'run'->>'run_id'=:'approved_run_id');
-- Existing immutable trigger prevents modifying/deleting a confirmed challenge.
-- No FORCE RLS: separately authenticated private OWNER must observe/drain all
-- affected leases/history. Runtime is neither owner nor BYPASSRLS nor a member.
-- Policy constants are frozen to one approved run; future runs require review,
-- not ALTER POLICY by runtime. Preserve prior evidence; do not drop old rows.
-- Assert effective postimage before any separately authorized COMMIT.
-- No automatic REVOKE of unexpected existing grants; fail/ROLLBACK for review.
WITH targets AS (
 SELECT c.oid,n.nspname||'.'||c.relname AS name FROM pg_catalog.pg_class c
 JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
 WHERE (n.nspname||'.'||c.relname) IN
 ('morpheus_changes_v1.bookings','morpheus_changes_v1.operations','morpheus_changes_v1.applied_events',
 'public.trinity_test_booking_claim','public.nexus_family_cancel_confirmations',
 'public.nexus_family_pilot_window_history','nexus_pilot_refresh_v1.fences','nexus_pilot_refresh_v1.operations'))
SELECT (SELECT count(*) FROM targets)=8
 AND NOT EXISTS (SELECT 1 FROM pg_catalog.pg_roles r WHERE (r.rolsuper OR r.rolbypassrls)
 AND pg_has_role('nexus_pilot_runtime_v1',r.oid,'MEMBER'))
 AND NOT EXISTS (SELECT 1 FROM targets t WHERE
 has_table_privilege('nexus_pilot_runtime_v1',t.oid,'INSERT,UPDATE,TRUNCATE,REFERENCES,TRIGGER')
 OR has_any_column_privilege('nexus_pilot_runtime_v1',t.oid,'REFERENCES')
 OR has_table_privilege('nexus_pilot_runtime_v1',t.oid,'SELECT WITH GRANT OPTION,INSERT WITH GRANT OPTION,UPDATE WITH GRANT OPTION,DELETE WITH GRANT OPTION,TRUNCATE WITH GRANT OPTION,REFERENCES WITH GRANT OPTION,TRIGGER WITH GRANT OPTION')
 OR has_any_column_privilege('nexus_pilot_runtime_v1',t.oid,'SELECT WITH GRANT OPTION,INSERT WITH GRANT OPTION,UPDATE WITH GRANT OPTION,REFERENCES WITH GRANT OPTION')
 OR (t.name NOT IN ('public.nexus_family_cancel_confirmations','nexus_pilot_refresh_v1.operations')
 AND has_table_privilege('nexus_pilot_runtime_v1',t.oid,'DELETE')))
 AND NOT EXISTS (SELECT 1 FROM targets t WHERE
 t.name IN ('public.nexus_family_pilot_window_history','nexus_pilot_refresh_v1.fences')
 AND has_any_column_privilege('nexus_pilot_runtime_v1',t.oid,'INSERT'))
 AND NOT EXISTS (SELECT 1 FROM targets t JOIN pg_catalog.pg_attribute a ON a.attrelid=t.oid
 WHERE a.attnum>0 AND NOT a.attisdropped
 AND has_column_privilege('nexus_pilot_runtime_v1',t.oid,a.attnum,'UPDATE')
 AND NOT (a.attname=ANY(CASE t.name
 WHEN 'morpheus_changes_v1.bookings' THEN ARRAY['pending','active','revision','starts','ends','service_id','buffer_before_seconds','buffer_after_seconds','buffer_policy_revision','buffer_policy_digest','etag','occupancy_digest']
 WHEN 'morpheus_changes_v1.operations' THEN ARRAY['state']
 WHEN 'public.trinity_test_booking_claim' THEN ARRAY['event_id','state','updated_at','occupancy_state','occupancy_revision','occupancy_release_json']
 WHEN 'public.nexus_family_cancel_confirmations' THEN ARRAY['challenge','snapshot_json','requested_event','expires_at','confirmation_event','confirmation_digest','operation_id']
 WHEN 'nexus_pilot_refresh_v1.fences' THEN ARRAY['lock_anchor']
 ELSE ARRAY[]::text[] END)))
 AND NOT has_table_privilege('nexus_pilot_runtime_v1','nexus_pilot_refresh_v1.private_approvals','SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
 AND NOT has_any_column_privilege('nexus_pilot_runtime_v1','nexus_pilot_refresh_v1.private_approvals','SELECT,INSERT,UPDATE,REFERENCES')
 AND NOT has_schema_privilege('nexus_pilot_runtime_v1','nexus_pilot_refresh_v1','CREATE')
 AND NOT has_schema_privilege('nexus_pilot_runtime_v1','nexus_pilot_refresh_v1','USAGE WITH GRANT OPTION')
 AS effective_acl_postimage_guard \gset
\if :effective_acl_postimage_guard
\else
ROLLBACK;
SELECT 1/0 AS review_guard_failed; -- ON_ERROR_STOP makes failure nonzero
\endif

-- Source-traced additional SELECT columns; no additional mutation privilege.
GRANT SELECT (clinic_id,event_digest,provider_state) ON public.nexus_family_pilot_meta_statuses TO nexus_pilot_runtime_v1;
GRANT SELECT (clinic_id,event_digest,role,event_kind,outcome) ON public.nexus_family_pilot_audit TO nexus_pilot_runtime_v1;
GRANT SELECT (active_run_id,duration_seconds) ON public.nexus_family_pilot_window TO nexus_pilot_runtime_v1;
GRANT SELECT (contact_digest,slot_id) ON public.nexus_family_calendar_writes TO nexus_pilot_runtime_v1;
GRANT SELECT (recorded_at) ON public.nexus_family_pilot_events TO nexus_pilot_runtime_v1;
GRANT SELECT (fingerprint) ON morpheus_changes_v1.operations TO nexus_pilot_runtime_v1;
GRANT SELECT (cancel_authorized,reschedule_authorized) ON nexus_google_write_policy_v1.policies TO nexus_pilot_runtime_v1;
GRANT SELECT (xmin) ON morpheus_changes_v1.applied_events TO nexus_pilot_runtime_v1;
ALTER TABLE public.nexus_family_pilot_meta_statuses ENABLE ROW LEVEL SECURITY;
CREATE POLICY pilot_runtime_clinic_read ON public.nexus_family_pilot_meta_statuses FOR SELECT TO nexus_pilot_runtime_v1 USING (clinic_id=:'approved_clinic_id');
CREATE POLICY pilot_runtime_clinic_insert ON public.nexus_family_pilot_meta_statuses FOR INSERT TO nexus_pilot_runtime_v1 WITH CHECK (clinic_id=:'approved_clinic_id');
ALTER TABLE public.nexus_family_pilot_audit ENABLE ROW LEVEL SECURITY;
CREATE POLICY pilot_runtime_clinic_read ON public.nexus_family_pilot_audit FOR SELECT TO nexus_pilot_runtime_v1 USING (clinic_id=:'approved_clinic_id');
CREATE POLICY pilot_runtime_clinic_insert ON public.nexus_family_pilot_audit FOR INSERT TO nexus_pilot_runtime_v1 WITH CHECK (clinic_id=:'approved_clinic_id');

-- FINAL_CATALOG_GUARD: after every GRANT and policy. No later mutation is allowed.
-- Exact effective table/column privileges include PUBLIC/inherited grants and xmin.
WITH expected AS (
 SELECT key AS relation,value AS spec FROM jsonb_each($final_acl${"morpheus_changes_v1.bookings":{"table":{"DELETE":false,"INSERT":false,"REFERENCES":false,"SELECT":false,"TRIGGER":false,"TRUNCATE":false,"UPDATE":false},"columns":{"active":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":true},"booking":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":false},"buffer_after_seconds":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":true},"buffer_before_seconds":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":true},"buffer_policy_digest":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":true},"buffer_policy_revision":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":true},"calendar":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":false},"clinic":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":false},"ends":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":true},"etag":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":true},"event":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":false},"occupancy_digest":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":true},"occupancy_version":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":false},"origin_claim_reference":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":false},"pending":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":true},"professional":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":false},"revision":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":true},"service_id":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":true},"starts":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":true},"unit":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":false}},"rls":true,"policies":{"pilot_runtime_clinic_read":"r","pilot_runtime_clinic_insert":"a","pilot_runtime_clinic_update":"w"}},"morpheus_changes_v1.operations":{"table":{"DELETE":false,"INSERT":false,"REFERENCES":false,"SELECT":false,"TRIGGER":false,"TRUNCATE":false,"UPDATE":false},"columns":{"booking":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":false},"calendar":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":false},"clinic":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":false},"confirmation_digest":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":false},"confirmation_reference":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":false},"ends":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":false},"fingerprint":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":false},"occupancy_fingerprint":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":false},"occupancy_version":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":false},"operation":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":false},"operation_id":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":false},"professional":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":false},"source_booking_revision":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":false},"source_buffer_after_seconds":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":false},"source_buffer_before_seconds":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":false},"source_buffer_policy_digest":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":false},"source_buffer_policy_revision":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":false},"source_ends":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":false},"source_occupancy_digest":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":false},"source_service_id":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":false},"source_starts":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":false},"starts":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":false},"state":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":true},"target_buffer_after_seconds":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":false},"target_buffer_before_seconds":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":false},"target_buffer_policy_digest":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":false},"target_buffer_policy_revision":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":false},"target_occupancy_digest":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":false},"target_service_id":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":false},"unit":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":false}},"rls":true,"policies":{"pilot_runtime_clinic_read":"r","pilot_runtime_clinic_insert":"a","pilot_runtime_clinic_update":"w"}},"morpheus_changes_v1.applied_events":{"table":{"DELETE":false,"INSERT":false,"REFERENCES":false,"SELECT":false,"TRIGGER":false,"TRUNCATE":false,"UPDATE":false},"columns":{"booking":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":false},"clinic":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":false},"event":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":false},"occupancy_fingerprint":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":false},"operation_id":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":false},"result_occupancy_digest":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":false},"resulting_etag":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":false},"revision":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":false},"source_booking_revision":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":false},"source_occupancy_digest":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":false},"xmin":{"SELECT":true}},"rls":true,"policies":{"pilot_runtime_clinic_read":"r","pilot_runtime_clinic_insert":"a"}},"public.trinity_test_booking_claim":{"table":{"DELETE":false,"INSERT":false,"REFERENCES":false,"SELECT":false,"TRIGGER":false,"TRUNCATE":false,"UPDATE":false},"columns":{"booking_id":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":false},"buffer_after_seconds":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":false},"buffer_before_seconds":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":false},"buffer_policy_digest":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":false},"buffer_policy_revision":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":false},"clinic_id":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":false},"confirmation_json":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":false},"confirmation_ref":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":false},"created_at":{"INSERT":false,"REFERENCES":false,"SELECT":false,"UPDATE":false},"ends_at":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":false},"event_id":{"INSERT":false,"REFERENCES":false,"SELECT":true,"UPDATE":true},"execution_expires_at":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":false},"execution_fence":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":false},"execution_id":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":false},"occupancy_digest":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":false},"occupancy_release_json":{"INSERT":false,"REFERENCES":false,"SELECT":true,"UPDATE":true},"occupancy_revision":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":true},"occupancy_state":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":true},"occupancy_version":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":false},"policy_version":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":false},"professional_id":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":false},"schema_version":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":false},"slot_key":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":false},"starts_at":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":false},"state":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":true},"updated_at":{"INSERT":false,"REFERENCES":false,"SELECT":false,"UPDATE":true}},"rls":true,"policies":{"pilot_runtime_clinic_read":"r","pilot_runtime_clinic_insert":"a","pilot_runtime_clinic_update":"w"}},"public.nexus_family_cancel_confirmations":{"table":{"DELETE":true,"INSERT":false,"REFERENCES":false,"SELECT":true,"TRIGGER":false,"TRUNCATE":false,"UPDATE":false},"columns":{"challenge":{"INSERT":true,"REFERENCES":false,"SELECT":false,"UPDATE":true},"clinic_id":{"INSERT":true,"REFERENCES":false,"SELECT":false,"UPDATE":false},"confirmation_digest":{"INSERT":false,"REFERENCES":false,"SELECT":false,"UPDATE":true},"confirmation_event":{"INSERT":false,"REFERENCES":false,"SELECT":false,"UPDATE":true},"contact_digest":{"INSERT":true,"REFERENCES":false,"SELECT":false,"UPDATE":false},"expires_at":{"INSERT":true,"REFERENCES":false,"SELECT":false,"UPDATE":true},"operation_id":{"INSERT":false,"REFERENCES":false,"SELECT":false,"UPDATE":true},"requested_event":{"INSERT":true,"REFERENCES":false,"SELECT":false,"UPDATE":true},"snapshot_json":{"INSERT":true,"REFERENCES":false,"SELECT":false,"UPDATE":true}},"rls":true,"policies":{"pilot_runtime_cancel_run":"*"}},"public.nexus_family_pilot_window_history":{"table":{"DELETE":false,"INSERT":false,"REFERENCES":false,"SELECT":true,"TRIGGER":false,"TRUNCATE":false,"UPDATE":false},"columns":{"actor_id":{"INSERT":false,"REFERENCES":false,"SELECT":false,"UPDATE":false},"approval_id":{"INSERT":false,"REFERENCES":false,"SELECT":false,"UPDATE":false},"clinic_id":{"INSERT":false,"REFERENCES":false,"SELECT":false,"UPDATE":false},"closes_at":{"INSERT":false,"REFERENCES":false,"SELECT":false,"UPDATE":false},"duration_seconds":{"INSERT":false,"REFERENCES":false,"SELECT":false,"UPDATE":false},"opens_at":{"INSERT":false,"REFERENCES":false,"SELECT":false,"UPDATE":false},"previous_run_id":{"INSERT":false,"REFERENCES":false,"SELECT":false,"UPDATE":false},"reason":{"INSERT":false,"REFERENCES":false,"SELECT":false,"UPDATE":false},"recorded_at":{"INSERT":false,"REFERENCES":false,"SELECT":false,"UPDATE":false},"run_id":{"INSERT":false,"REFERENCES":false,"SELECT":false,"UPDATE":false},"source_created_at":{"INSERT":false,"REFERENCES":false,"SELECT":false,"UPDATE":false}},"rls":true,"policies":{"pilot_runtime_history_read":"r"}},"nexus_pilot_refresh_v1.fences":{"table":{"DELETE":false,"INSERT":false,"REFERENCES":false,"SELECT":true,"TRIGGER":false,"TRUNCATE":false,"UPDATE":false},"columns":{"authority_until":{"INSERT":false,"REFERENCES":false,"SELECT":false,"UPDATE":false},"clinic_id":{"INSERT":false,"REFERENCES":false,"SELECT":false,"UPDATE":false},"custodian_nonce":{"INSERT":false,"REFERENCES":false,"SELECT":false,"UPDATE":false},"generation":{"INSERT":false,"REFERENCES":false,"SELECT":false,"UPDATE":false},"group_id":{"INSERT":false,"REFERENCES":false,"SELECT":true,"UPDATE":false},"lock_anchor":{"INSERT":false,"REFERENCES":false,"SELECT":false,"UPDATE":true},"maintenance_until":{"INSERT":false,"REFERENCES":false,"SELECT":false,"UPDATE":false},"owner_nonce":{"INSERT":false,"REFERENCES":false,"SELECT":false,"UPDATE":false},"read_refresh_authorized":{"INSERT":false,"REFERENCES":false,"SELECT":false,"UPDATE":false},"refresh_ready_until":{"INSERT":false,"REFERENCES":false,"SELECT":false,"UPDATE":false},"run_id":{"INSERT":false,"REFERENCES":false,"SELECT":false,"UPDATE":false},"state":{"INSERT":false,"REFERENCES":false,"SELECT":true,"UPDATE":false},"write_refresh_authorized":{"INSERT":false,"REFERENCES":false,"SELECT":false,"UPDATE":false}},"rls":true,"policies":{"pilot_runtime_fence_read":"r","pilot_runtime_fence_lock":"w"}},"nexus_pilot_refresh_v1.operations":{"table":{"DELETE":true,"INSERT":false,"REFERENCES":false,"SELECT":true,"TRIGGER":false,"TRUNCATE":false,"UPDATE":false},"columns":{"generation":{"INSERT":true,"REFERENCES":false,"SELECT":false,"UPDATE":false},"group_id":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":false},"kind":{"INSERT":true,"REFERENCES":false,"SELECT":false,"UPDATE":false},"operation_id":{"INSERT":true,"REFERENCES":false,"SELECT":false,"UPDATE":false},"started_at":{"INSERT":true,"REFERENCES":false,"SELECT":false,"UPDATE":false}},"rls":true,"policies":{"pilot_runtime_lease_select":"r","pilot_runtime_lease_delete":"d","pilot_runtime_lease_insert":"a"}},"public.nexus_family_pilot_meta_statuses":{"table":{"DELETE":false,"INSERT":false,"REFERENCES":false,"SELECT":false,"TRIGGER":false,"TRUNCATE":false,"UPDATE":false},"columns":{"clinic_id":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":false},"event_digest":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":false},"provider_state":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":false},"recorded_at":{"INSERT":false,"REFERENCES":false,"SELECT":false,"UPDATE":false}},"rls":true,"policies":{"pilot_runtime_clinic_read":"r","pilot_runtime_clinic_insert":"a"}},"public.nexus_family_pilot_audit":{"table":{"DELETE":false,"INSERT":false,"REFERENCES":false,"SELECT":false,"TRIGGER":false,"TRUNCATE":false,"UPDATE":false},"columns":{"clinic_id":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":false},"event_digest":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":false},"event_kind":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":false},"outcome":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":false},"recorded_at":{"INSERT":false,"REFERENCES":false,"SELECT":false,"UPDATE":false},"role":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":false}},"rls":true,"policies":{"pilot_runtime_clinic_read":"r","pilot_runtime_clinic_insert":"a"}},"public.nexus_family_pilot_window":{"table":{"DELETE":false,"INSERT":false,"REFERENCES":false,"SELECT":false,"TRIGGER":false,"TRUNCATE":false,"UPDATE":false},"columns":{"active_run_id":{"INSERT":false,"REFERENCES":false,"SELECT":true,"UPDATE":false},"clinic_id":{"INSERT":false,"REFERENCES":false,"SELECT":true,"UPDATE":false},"closes_at":{"INSERT":false,"REFERENCES":false,"SELECT":true,"UPDATE":false},"created_at":{"INSERT":false,"REFERENCES":false,"SELECT":false,"UPDATE":true},"duration_seconds":{"INSERT":false,"REFERENCES":false,"SELECT":true,"UPDATE":false},"opens_at":{"INSERT":false,"REFERENCES":false,"SELECT":true,"UPDATE":false}},"rls":false,"policies":{}},"public.nexus_family_calendar_writes":{"table":{"DELETE":false,"INSERT":false,"REFERENCES":false,"SELECT":false,"TRIGGER":false,"TRUNCATE":false,"UPDATE":false},"columns":{"attempted_at":{"INSERT":false,"REFERENCES":false,"SELECT":true,"UPDATE":true},"binding_json":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":false},"booking_id":{"INSERT":true,"REFERENCES":false,"SELECT":false,"UPDATE":false},"clinic_id":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":false},"contact_digest":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":false},"etag":{"INSERT":false,"REFERENCES":false,"SELECT":true,"UPDATE":true},"event_id":{"INSERT":false,"REFERENCES":false,"SELECT":true,"UPDATE":true},"fingerprint":{"INSERT":true,"REFERENCES":false,"SELECT":false,"UPDATE":false},"operation_id":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":false},"revision":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":true},"slot_id":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":false},"source_event_digest":{"INSERT":true,"REFERENCES":false,"SELECT":false,"UPDATE":false},"state":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":true},"updated_at":{"INSERT":false,"REFERENCES":false,"SELECT":false,"UPDATE":true}},"rls":false,"policies":{}},"public.nexus_family_pilot_events":{"table":{"DELETE":false,"INSERT":false,"REFERENCES":false,"SELECT":false,"TRIGGER":false,"TRUNCATE":false,"UPDATE":false},"columns":{"clinic_id":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":false},"delivery_state":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":true},"event_digest":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":false},"recorded_at":{"INSERT":false,"REFERENCES":false,"SELECT":true,"UPDATE":false},"reply_payload":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":false},"reply_text":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":true},"sender_digest":{"INSERT":true,"REFERENCES":false,"SELECT":true,"UPDATE":false}},"rls":false,"policies":{}},"nexus_google_write_policy_v1.policies":{"table":{"DELETE":false,"INSERT":false,"REFERENCES":false,"SELECT":false,"TRIGGER":false,"TRUNCATE":false,"UPDATE":false},"columns":{"binding_hash":{"INSERT":false,"REFERENCES":false,"SELECT":true,"UPDATE":false},"cancel_authorized":{"INSERT":false,"REFERENCES":false,"SELECT":true,"UPDATE":false},"ciphertext":{"INSERT":false,"REFERENCES":false,"SELECT":true,"UPDATE":false},"clinic_write_consented":{"INSERT":false,"REFERENCES":false,"SELECT":true,"UPDATE":false},"create_authorized":{"INSERT":false,"REFERENCES":false,"SELECT":true,"UPDATE":false},"key_id":{"INSERT":false,"REFERENCES":false,"SELECT":true,"UPDATE":false},"nonce":{"INSERT":false,"REFERENCES":false,"SELECT":true,"UPDATE":false},"paused":{"INSERT":false,"REFERENCES":false,"SELECT":true,"UPDATE":false},"refresh_authorized":{"INSERT":false,"REFERENCES":false,"SELECT":true,"UPDATE":false},"reschedule_authorized":{"INSERT":false,"REFERENCES":false,"SELECT":true,"UPDATE":false},"revision":{"INSERT":false,"REFERENCES":false,"SELECT":true,"UPDATE":false},"revoked":{"INSERT":false,"REFERENCES":false,"SELECT":true,"UPDATE":false},"valid_until":{"INSERT":false,"REFERENCES":false,"SELECT":true,"UPDATE":false},"write_enrollment_authorized":{"INSERT":false,"REFERENCES":false,"SELECT":true,"UPDATE":false}},"rls":false,"policies":{}}}$final_acl$::jsonb)
), targets AS (
 SELECT e.*,c.oid,c.relowner,c.relrowsecurity,c.relforcerowsecurity,n.nspname
 FROM expected e LEFT JOIN pg_class c ON c.oid=to_regclass(e.relation)
 LEFT JOIN pg_namespace n ON n.oid=c.relnamespace
)
SELECT (SELECT count(*)=14 AND bool_and(oid IS NOT NULL
 AND relowner=(SELECT oid FROM pg_roles WHERE rolname=current_user)
 AND relrowsecurity=(spec->>'rls')::boolean AND NOT relforcerowsecurity) FROM targets)
 AND (SELECT count(*)=10 FROM targets WHERE relrowsecurity)
 AND EXISTS(SELECT 1 FROM pg_roles WHERE rolname='nexus_pilot_runtime_v1'
  AND NOT rolsuper AND NOT rolbypassrls AND NOT rolcreatedb AND NOT rolcreaterole)
 AND NOT EXISTS(SELECT 1 FROM pg_roles WHERE (rolsuper OR rolbypassrls)
  AND pg_has_role('nexus_pilot_runtime_v1',oid,'MEMBER'))
 AND NOT pg_has_role('nexus_pilot_runtime_v1',current_user,'MEMBER')
 AND NOT EXISTS(SELECT 1 FROM targets t WHERE
  has_schema_privilege('nexus_pilot_runtime_v1',t.nspname,'CREATE')
  OR NOT has_schema_privilege('nexus_pilot_runtime_v1',t.nspname,'USAGE'))
 AND NOT EXISTS(SELECT 1 FROM targets t CROSS JOIN
  (VALUES('SELECT'),('INSERT'),('UPDATE'),('DELETE'),('TRUNCATE'),('REFERENCES'),('TRIGGER')) AS p(privilege)
  WHERE has_table_privilege('nexus_pilot_runtime_v1',t.oid,p.privilege)
    IS DISTINCT FROM COALESCE((t.spec->'table'->>p.privilege)::boolean,false)
  OR has_table_privilege('nexus_pilot_runtime_v1',t.oid,p.privilege||' WITH GRANT OPTION'))
 AND NOT EXISTS(SELECT 1 FROM targets t WHERE CASE
  WHEN current_setting('server_version_num')::int>=170000 THEN has_table_privilege('nexus_pilot_runtime_v1',t.oid,'MAINTAIN')
  ELSE false END)
 AND NOT EXISTS(SELECT 1 FROM targets t CROSS JOIN LATERAL jsonb_object_keys(t.spec->'columns') AS k(column_name)
  WHERE NOT EXISTS(SELECT 1 FROM pg_attribute a WHERE a.attrelid=t.oid AND a.attname=k.column_name AND NOT a.attisdropped))
 AND NOT EXISTS(SELECT 1 FROM targets t JOIN pg_attribute a ON a.attrelid=t.oid
  CROSS JOIN (VALUES('SELECT'),('INSERT'),('UPDATE'),('REFERENCES')) AS p(privilege)
  WHERE a.attnum<>0 AND NOT a.attisdropped AND (
   (a.attnum>0 AND NOT (t.spec->'columns' ? a.attname))
   OR has_column_privilege('nexus_pilot_runtime_v1',t.oid,a.attnum,p.privilege)
      IS DISTINCT FROM (COALESCE((t.spec->'table'->>p.privilege)::boolean,false)
       OR COALESCE((t.spec->'columns'->a.attname->>p.privilege)::boolean,false))
   OR has_column_privilege('nexus_pilot_runtime_v1',t.oid,a.attnum,p.privilege||' WITH GRANT OPTION')))
 AND NOT EXISTS(SELECT 1 FROM targets t WHERE
  (SELECT count(*) FROM pg_policy p WHERE p.polrelid=t.oid)
   <> (SELECT count(*) FROM jsonb_object_keys(t.spec->'policies')))
 AND NOT EXISTS(SELECT 1 FROM targets t CROSS JOIN LATERAL jsonb_each_text(t.spec->'policies') AS e(name,cmd)
  WHERE NOT EXISTS(SELECT 1 FROM pg_policy p WHERE p.polrelid=t.oid AND p.polname=e.name
   AND p.polcmd::text=e.cmd AND p.polpermissive
   AND p.polroles=ARRAY[(SELECT oid FROM pg_roles WHERE rolname='nexus_pilot_runtime_v1')]))
 AND NOT EXISTS(SELECT 1 FROM targets t JOIN pg_policy p ON p.polrelid=t.oid
  WHERE t.relation IN ('morpheus_changes_v1.bookings','morpheus_changes_v1.operations','morpheus_changes_v1.applied_events',
   'public.trinity_test_booking_claim','public.nexus_family_pilot_meta_statuses','public.nexus_family_pilot_audit')
  AND (CASE WHEN p.polcmd IN ('r','w') THEN pg_get_expr(p.polqual,p.polrelid)
    IS DISTINCT FROM format('(%I = %L::text)',CASE WHEN t.relation LIKE 'morpheus_changes_v1.%' THEN 'clinic' ELSE 'clinic_id' END,:'approved_clinic_id') ELSE false END
   OR CASE WHEN p.polcmd IN ('a','w') THEN pg_get_expr(p.polwithcheck,p.polrelid)
    IS DISTINCT FROM format('(%I = %L::text)',CASE WHEN t.relation LIKE 'morpheus_changes_v1.%' THEN 'clinic' ELSE 'clinic_id' END,:'approved_clinic_id') ELSE false END))
 AND NOT has_table_privilege('nexus_pilot_runtime_v1','nexus_pilot_refresh_v1.private_approvals','SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
 AND NOT has_any_column_privilege('nexus_pilot_runtime_v1','nexus_pilot_refresh_v1.private_approvals','SELECT,INSERT,UPDATE,REFERENCES')
 AS final_catalog_acl_rls_guard \gset
\if :final_catalog_acl_rls_guard
\else
\echo FINAL_CATALOG_GUARD_FAILED
ROLLBACK;
SELECT 1/0 AS final_catalog_guard_failed;
\endif


ROLLBACK;
-- Session-only reset after SET LOCAL rolls back; no schema/permission change.
SET search_path=pg_catalog;
WITH tables AS (
 SELECT c.oid,n.nspname,c.relname,c.relowner,c.relacl::text,c.relrowsecurity,c.relforcerowsecurity
 FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
 WHERE n.nspname IN ('public','morpheus_changes_v1','nexus_pilot_refresh_v1','nexus_google_write_policy_v1') AND c.relkind IN ('r','p','S','v')
), summary AS (
 SELECT jsonb_build_object(
 'relations',(SELECT jsonb_agg(to_jsonb(t) ORDER BY nspname,relname) FROM tables t),
 'columns',(SELECT jsonb_agg(jsonb_build_array(a.attrelid,a.attnum,a.attname,a.atttypid,a.atttypmod,a.attnotnull,a.attacl::text,d.adbin::text) ORDER BY a.attrelid,a.attnum) FROM pg_attribute a JOIN tables t ON t.oid=a.attrelid LEFT JOIN pg_attrdef d ON d.adrelid=a.attrelid AND d.adnum=a.attnum WHERE a.attnum>0 AND NOT a.attisdropped),
 'constraints',(SELECT jsonb_agg(jsonb_build_array(c.conrelid,c.conname,c.contype,pg_get_constraintdef(c.oid)) ORDER BY c.conrelid,c.conname) FROM pg_constraint c JOIN tables t ON t.oid=c.conrelid),
 'policies',(SELECT jsonb_agg(jsonb_build_array(p.polrelid,p.polname,p.polcmd,p.polpermissive,p.polroles,p.polqual::text,p.polwithcheck::text) ORDER BY p.polrelid,p.polname) FROM pg_policy p JOIN tables t ON t.oid=p.polrelid),
 'functions',(SELECT jsonb_agg(jsonb_build_array(p.oid,p.proname,p.proowner,p.proacl::text,p.prosrc) ORDER BY p.oid) FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace WHERE n.nspname IN ('public','morpheus_changes_v1','nexus_pilot_refresh_v1','nexus_google_write_policy_v1')),
 'defaults',(SELECT jsonb_agg(jsonb_build_array(d.defaclrole,d.defaclnamespace,d.defaclobjtype,d.defaclacl::text) ORDER BY d.defaclrole,d.defaclnamespace,d.defaclobjtype) FROM pg_default_acl d JOIN pg_namespace n ON n.oid=d.defaclnamespace WHERE n.nspname IN ('public','morpheus_changes_v1','nexus_pilot_refresh_v1','nexus_google_write_policy_v1'))
 ) AS value
) SELECT md5(value::text) AS after_catalog_hash FROM summary \gset
SELECT :'before_catalog_hash'=:'after_catalog_hash' AS rehearsal_rollback_verified \gset
\if :rehearsal_rollback_verified
\echo CONNECTED_REHEARSAL_ROLLBACK_VERIFIED
\else
SELECT 1/0 AS rehearsal_rollback_catalog_mismatch;
\endif
