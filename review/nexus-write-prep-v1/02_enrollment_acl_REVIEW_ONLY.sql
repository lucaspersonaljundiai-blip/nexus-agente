-- REVIEW ONLY, NOT EXECUTED. Requires explicit owner approval and independent ACL audit.
-- Stage A enrolls credential only. It cannot load encrypted WRITE credentials for use.
BEGIN;
SET LOCAL lock_timeout='2s';
GRANT USAGE ON SCHEMA nexus_google_write_policy_v1,nexus_google_write_oauth_v1 TO nexus_pilot_runtime_v1;
GRANT SELECT ON nexus_google_write_policy_v1.policies TO nexus_pilot_runtime_v1;
GRANT SELECT,INSERT,DELETE ON nexus_google_write_oauth_v1.intents TO nexus_pilot_runtime_v1;
GRANT SELECT,INSERT,DELETE ON nexus_google_write_oauth_v1.credential_locks TO nexus_pilot_runtime_v1;
GRANT INSERT ON nexus_google_write_oauth_v1.credentials TO nexus_pilot_runtime_v1;
GRANT SELECT(binding_hash,credential_ref) ON nexus_google_write_oauth_v1.credentials TO nexus_pilot_runtime_v1;
COMMIT;
-- No ownership, CREATE, grant option, sequence, policy mutation, UPDATE/DELETE credentials.
-- Future actual WRITE requires separately approved credentials SELECT columns and operational journal.
