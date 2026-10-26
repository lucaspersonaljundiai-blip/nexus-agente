-- Explicit isolated TEST migration only. No rows, grants, activation or backfill.
-- Requires reviewed original CREATE v2 + occupancy columns and Morpheus v2.
-- Administrative owner writes immutable roster revisions; runtime SELECT only.
-- Runtime must have no ownership/membership/DDL bypass; protected schema/search_path required.
BEGIN;
CREATE TABLE nexus_test_create_roster (
 roster_id TEXT PRIMARY KEY, revision BIGINT NOT NULL CHECK(revision>0),
 configuration TEXT NOT NULL CHECK(octet_length(configuration) BETWEEN 1 AND 32768)
);
CREATE TABLE nexus_test_create_prompts (
 prompt_id TEXT PRIMARY KEY,
 roster_id TEXT NOT NULL REFERENCES nexus_test_create_roster(roster_id),
 roster_revision BIGINT NOT NULL CHECK(roster_revision>0),
 command_json TEXT NOT NULL CHECK(octet_length(command_json) BETWEEN 1 AND 16384),
 reply_text TEXT NOT NULL, created_at TIMESTAMPTZ NOT NULL,
 expires_at TIMESTAMPTZ NOT NULL CHECK(expires_at>created_at),
 consumed_ingress TEXT UNIQUE,
 execution_fence BIGINT UNIQUE CHECK(execution_fence>0),
 UNIQUE(roster_id,roster_revision),
 CHECK((consumed_ingress IS NULL)=(execution_fence IS NULL))
);
CREATE SEQUENCE nexus_test_create_fence_seq AS BIGINT NO CYCLE;
REVOKE ALL ON nexus_test_create_roster,nexus_test_create_prompts FROM PUBLIC;
REVOKE ALL ON SEQUENCE nexus_test_create_fence_seq FROM PUBLIC;
COMMIT;
