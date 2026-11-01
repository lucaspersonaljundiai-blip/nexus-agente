-- REVIEW ONLY. Fixed pilot clinic, append-only reply correlation. No business-row mutation.
-- Requires separate approval and isolated PostgreSQL validation before COMMIT.
BEGIN;
SET LOCAL lock_timeout='2s';
SET LOCAL statement_timeout='10s';
SET LOCAL search_path=pg_catalog,public;
DO $$
BEGIN
 IF current_database()<>'nexus_whatsapp_test_inbox' OR current_user<>'nexus_whatsapp_test_inbox_user'
 OR session_user<>current_user OR NOT COALESCE((SELECT ssl FROM pg_stat_ssl WHERE pid=pg_backend_pid()),false)
 THEN RAISE EXCEPTION 'Private target required'; END IF;
 IF NOT EXISTS(SELECT 1 FROM pg_roles WHERE rolname='nexus_pilot_runtime_v1' AND NOT rolsuper AND NOT rolbypassrls AND NOT rolcreaterole AND NOT rolcreatedb)
 OR EXISTS(SELECT 1 FROM pg_roles r WHERE (r.rolsuper OR r.rolbypassrls OR r.rolname=current_user) AND pg_has_role('nexus_pilot_runtime_v1',r.oid,'MEMBER'))
 THEN RAISE EXCEPTION 'Runtime custody mismatch'; END IF;
END $$;
LOCK TABLE public.nexus_family_reply_refs IN ACCESS EXCLUSIVE MODE;
DO $$
BEGIN
 IF NOT EXISTS(SELECT 1 FROM pg_class WHERE oid='public.nexus_family_reply_refs'::regclass AND relowner=(SELECT oid FROM pg_roles WHERE rolname=current_user) AND NOT relrowsecurity AND NOT relforcerowsecurity)
 OR EXISTS(SELECT 1 FROM pg_policy WHERE polrelid='public.nexus_family_reply_refs'::regclass)
 OR NOT has_table_privilege('nexus_pilot_runtime_v1','public.nexus_family_reply_refs','SELECT')
 OR has_table_privilege('nexus_pilot_runtime_v1','public.nexus_family_reply_refs','INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
 OR has_any_column_privilege('nexus_pilot_runtime_v1','public.nexus_family_reply_refs','INSERT,UPDATE,REFERENCES')
 OR has_table_privilege('nexus_pilot_runtime_v1','public.nexus_family_reply_refs','SELECT WITH GRANT OPTION')
 OR has_any_column_privilege('nexus_pilot_runtime_v1','public.nexus_family_reply_refs','SELECT WITH GRANT OPTION')
 THEN RAISE EXCEPTION 'Exact read-only preimage required'; END IF;
 IF (SELECT count(*) FROM pg_attribute WHERE attrelid='public.nexus_family_reply_refs'::regclass AND attnum>0 AND NOT attisdropped)<>3
 OR EXISTS(SELECT 1 FROM pg_attribute WHERE attrelid='public.nexus_family_reply_refs'::regclass AND attnum>0 AND NOT attisdropped AND (attname NOT IN ('clinic_id','provider_ref','event_digest') OR atttypid<>'text'::regtype OR NOT attnotnull))
 THEN RAISE EXCEPTION 'Reply reference schema changed'; END IF;
END $$;
GRANT INSERT(clinic_id,provider_ref,event_digest) ON public.nexus_family_reply_refs TO nexus_pilot_runtime_v1;
ALTER TABLE public.nexus_family_reply_refs ENABLE ROW LEVEL SECURITY;
CREATE POLICY pilot_runtime_reply_refs_read ON public.nexus_family_reply_refs FOR SELECT TO nexus_pilot_runtime_v1 USING (true);
CREATE POLICY pilot_runtime_reply_refs_insert ON public.nexus_family_reply_refs FOR INSERT TO nexus_pilot_runtime_v1
 WITH CHECK (clinic_id='nexus-piloto' AND EXISTS (
 SELECT 1 FROM public.nexus_family_pilot_events e
 WHERE e.clinic_id=nexus_family_reply_refs.clinic_id AND e.event_digest=nexus_family_reply_refs.event_digest
 AND e.delivery_state IN ('attempted','accepted','unknown')));
-- Mirrors the existing bind_accepted_reply state contract, not permission to resend.
-- No UPDATE/DELETE on refs, no history rewrite, no new run or provider attempt.
DO $$
BEGIN
 IF has_table_privilege('nexus_pilot_runtime_v1','public.nexus_family_reply_refs','INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
 OR has_any_column_privilege('nexus_pilot_runtime_v1','public.nexus_family_reply_refs','UPDATE,REFERENCES')
 OR has_table_privilege('nexus_pilot_runtime_v1','public.nexus_family_reply_refs','SELECT WITH GRANT OPTION,INSERT WITH GRANT OPTION,UPDATE WITH GRANT OPTION,DELETE WITH GRANT OPTION,TRUNCATE WITH GRANT OPTION,REFERENCES WITH GRANT OPTION,TRIGGER WITH GRANT OPTION')
 OR has_any_column_privilege('nexus_pilot_runtime_v1','public.nexus_family_reply_refs','SELECT WITH GRANT OPTION,INSERT WITH GRANT OPTION,UPDATE WITH GRANT OPTION,REFERENCES WITH GRANT OPTION')
 OR NOT (has_column_privilege('nexus_pilot_runtime_v1','public.nexus_family_reply_refs','clinic_id','INSERT') AND has_column_privilege('nexus_pilot_runtime_v1','public.nexus_family_reply_refs','provider_ref','INSERT') AND has_column_privilege('nexus_pilot_runtime_v1','public.nexus_family_reply_refs','event_digest','INSERT'))
 OR NOT EXISTS(SELECT 1 FROM pg_class WHERE oid='public.nexus_family_reply_refs'::regclass AND relrowsecurity AND NOT relforcerowsecurity)
 OR (SELECT count(*) FROM pg_policy WHERE polrelid='public.nexus_family_reply_refs'::regclass)<>2
 THEN RAISE EXCEPTION 'Reply reference postimage mismatch'; END IF;
END $$;
ROLLBACK;
