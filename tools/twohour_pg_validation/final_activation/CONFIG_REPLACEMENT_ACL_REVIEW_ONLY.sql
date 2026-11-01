-- REVIEW ONLY. Dedicated authenticated service-config approver, not runtime.
-- Adds only the second head-CAS column required by the existing approval API.
-- Does not modify configuration, grants, sessions, revocation or audit rows.
BEGIN;
SET LOCAL lock_timeout='2s';
SET LOCAL statement_timeout='10s';
SET LOCAL search_path=pg_catalog,public;
DO $$
BEGIN
 IF current_database()<>'nexus_whatsapp_test_inbox' OR current_user<>'nexus_whatsapp_test_inbox_user'
 OR session_user<>current_user OR NOT COALESCE((SELECT ssl FROM pg_stat_ssl WHERE pid=pg_backend_pid()),false)
 THEN RAISE EXCEPTION 'Private target required'; END IF;
 IF NOT EXISTS(SELECT 1 FROM pg_roles WHERE rolname='nexus_pilot_config_approver_v1'
   AND NOT rolsuper AND NOT rolbypassrls AND NOT rolcreaterole AND NOT rolcreatedb AND NOT rolreplication)
 OR EXISTS(SELECT 1 FROM pg_roles r WHERE r.rolname<>'nexus_pilot_config_approver_v1'
   AND pg_has_role('nexus_pilot_config_approver_v1',r.oid,'MEMBER'))
 THEN RAISE EXCEPTION 'Dedicated approver custody mismatch'; END IF;
END $$;
LOCK TABLE nexus_approved_service_config_v1.heads IN ACCESS EXCLUSIVE MODE;
DO $$
BEGIN
 IF NOT EXISTS(SELECT 1 FROM pg_class WHERE oid='nexus_approved_service_config_v1.heads'::regclass
   AND relowner=(SELECT oid FROM pg_roles WHERE rolname=current_user) AND NOT relrowsecurity AND NOT relforcerowsecurity)
 OR EXISTS(SELECT 1 FROM pg_policy WHERE polrelid='nexus_approved_service_config_v1.heads'::regclass)
 OR (SELECT count(*) FROM pg_attribute WHERE attrelid='nexus_approved_service_config_v1.heads'::regclass AND attnum>0 AND NOT attisdropped)<>6
 OR NOT EXISTS(SELECT 1 FROM pg_attribute WHERE attrelid='nexus_approved_service_config_v1.heads'::regclass
   AND attname='updated_at' AND atttypid='timestamptz'::regtype AND attnotnull AND NOT attisdropped)
 OR NOT has_table_privilege('nexus_pilot_config_approver_v1','nexus_approved_service_config_v1.heads','SELECT')
 OR NOT has_column_privilege('nexus_pilot_config_approver_v1','nexus_approved_service_config_v1.heads','revision','UPDATE')
 OR has_table_privilege('nexus_pilot_config_approver_v1','nexus_approved_service_config_v1.heads','UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
 OR EXISTS(SELECT 1 FROM pg_attribute a WHERE a.attrelid='nexus_approved_service_config_v1.heads'::regclass
   AND a.attnum>0 AND NOT a.attisdropped AND a.attname<>'revision'
   AND has_column_privilege('nexus_pilot_config_approver_v1',a.attrelid,a.attnum,'UPDATE'))
 OR has_table_privilege('nexus_pilot_config_approver_v1','nexus_approved_service_config_v1.heads','SELECT WITH GRANT OPTION,INSERT WITH GRANT OPTION,UPDATE WITH GRANT OPTION,DELETE WITH GRANT OPTION,TRUNCATE WITH GRANT OPTION,REFERENCES WITH GRANT OPTION,TRIGGER WITH GRANT OPTION')
 OR has_any_column_privilege('nexus_pilot_config_approver_v1','nexus_approved_service_config_v1.heads','SELECT WITH GRANT OPTION,INSERT WITH GRANT OPTION,UPDATE WITH GRANT OPTION,REFERENCES WITH GRANT OPTION')
 OR has_table_privilege('nexus_pilot_config_approver_v1','nexus_approved_service_config_v1.revisions','UPDATE,DELETE,TRUNCATE,TRIGGER')
 OR has_any_column_privilege('nexus_pilot_config_approver_v1','nexus_approved_service_config_v1.revisions','UPDATE')
 OR has_table_privilege('nexus_pilot_config_approver_v1','nexus_service_config_admin_v1.grants','INSERT,UPDATE,DELETE,TRUNCATE,TRIGGER')
 OR has_any_column_privilege('nexus_pilot_config_approver_v1','nexus_service_config_admin_v1.grants','INSERT,UPDATE')
 THEN RAISE EXCEPTION 'Exact first-only approver ACL preimage required'; END IF;
END $$;
GRANT UPDATE(updated_at) ON nexus_approved_service_config_v1.heads TO nexus_pilot_config_approver_v1;
DO $$
BEGIN
 IF NOT has_column_privilege('nexus_pilot_config_approver_v1','nexus_approved_service_config_v1.heads','updated_at','UPDATE')
 OR has_table_privilege('nexus_pilot_config_approver_v1','nexus_approved_service_config_v1.heads','UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
 OR EXISTS(SELECT 1 FROM pg_attribute a WHERE a.attrelid='nexus_approved_service_config_v1.heads'::regclass
   AND a.attnum>0 AND NOT a.attisdropped AND a.attname NOT IN ('revision','updated_at')
   AND has_column_privilege('nexus_pilot_config_approver_v1',a.attrelid,a.attnum,'UPDATE'))
 OR has_column_privilege('nexus_pilot_config_approver_v1','nexus_approved_service_config_v1.heads','updated_at','UPDATE WITH GRANT OPTION')
 THEN RAISE EXCEPTION 'Exact replacement approver ACL postimage required'; END IF;
END $$;
-- Default is rollback. Explicit approval and isolated validation required before application.
ROLLBACK;
