-- Read-only preflight for the free NEXUS enrollment pilot.
-- Run through an existing private PostgreSQL administration session.
BEGIN READ ONLY;
SET LOCAL statement_timeout = '5s';
SELECT current_database() = 'nexus_whatsapp_inbox_teste' AS correct_database,
       EXISTS (SELECT 1 FROM pg_catalog.pg_roles
               WHERE rolname = 'nexus_pilot_runtime_v1' AND rolcanlogin)
           AS runtime_login_exists,
       to_regnamespace('nexus_operator_v1') IS NOT NULL AS operator_schema_exists,
       to_regnamespace('nexus_identification_v1') IS NOT NULL AS identification_schema_exists,
       to_regnamespace('nexus_oauth_v1') IS NOT NULL AS oauth_schema_exists;
ROLLBACK;
