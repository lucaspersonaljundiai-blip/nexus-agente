-- Least-privilege grants for the V6 runtime role.
-- Run as the owner that created nexus_v6_test after the schema migration.
-- The login role must be created separately by an authorized DB administrator.
-- Example: psql -v ON_ERROR_STOP=1 -v v6_app_role=nexus_v6_runtime -f this_file.sql
\if :{?v6_app_role}
\else
  \echo 'Required psql variable v6_app_role is missing'
  \quit 3
\endif

BEGIN;
GRANT USAGE ON SCHEMA nexus_v6_test TO :"v6_app_role";
GRANT SELECT, INSERT, UPDATE
  ON ALL TABLES IN SCHEMA nexus_v6_test TO :"v6_app_role";
ALTER DEFAULT PRIVILEGES IN SCHEMA nexus_v6_test
  GRANT SELECT, INSERT, UPDATE ON TABLES TO :"v6_app_role";
COMMIT;

-- Intentionally do NOT grant CREATE on the schema, DELETE on tables,
-- TRUNCATE, ownership, role administration, or privileges outside V6.
