-- NEXUS V6: strict allowlist of ONLY the five reviewed runtime tables.
-- Run as the owner of nexus_v6_test after reviewing the target database.
-- The login role must be provisioned separately by an authorized operator.
-- Example: psql -v ON_ERROR_STOP=1 -v v6_app_role=nexus_v6_runtime -f this_file.sql
\if :{?v6_app_role}
\else
  \echo 'Required psql variable v6_app_role is missing'
  \quit 3
\endif

BEGIN;
GRANT USAGE ON SCHEMA nexus_v6_test TO :"v6_app_role";
GRANT SELECT ON TABLE nexus_v6_test.runs TO :"v6_app_role";
GRANT EXECUTE ON FUNCTION nexus_v6_test.locked_run_state(TEXT) TO :"v6_app_role";
GRANT SELECT, INSERT, UPDATE ON TABLE
  nexus_v6_test.bookings,
  nexus_v6_test.leases,
  nexus_v6_test.offers,
  nexus_v6_test.outbound_attempts TO :"v6_app_role";
COMMIT;

-- Intentionally NO "ON ALL TABLES" and NO "ALTER DEFAULT PRIVILEGES".
-- Future relations, including confidential internal/audit tables, MUST NOT
-- inherit permissions. Runtime gets no CREATE, DELETE, TRUNCATE or ownership.
-- If a broad grant/default privilege was ever applied to a persistent DB,
-- audit its actual existing ACL/default ACL under the original grantor and
-- review a precise revocation separately; this script does not silently
-- remove grants belonging to other environments or roles.
