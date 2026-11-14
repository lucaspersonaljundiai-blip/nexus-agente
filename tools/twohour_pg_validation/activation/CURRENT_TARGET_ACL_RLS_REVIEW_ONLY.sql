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
BEGIN;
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
ROLLBACK;
