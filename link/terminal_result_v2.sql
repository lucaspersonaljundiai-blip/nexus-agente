-- SPECIFICATION ONLY. Do not apply to pilot DB. Requires LINK schema ownership
-- review, PR117 terminal-identity CHECK, dedicated DB and approved migration.
-- No backfill: v1 receipts remain NULL and cannot prove a v2 result.
BEGIN;
ALTER TABLE link_event_receipts ADD COLUMN terminal_result text;
ALTER TABLE link_event_receipts ADD CONSTRAINT link_terminal_result_bound
 CHECK (terminal_result IS NULL OR octet_length(terminal_result) BETWEEN 1 AND 4096);
-- Application writes canonical v2 envelope and its domain-separated digest in
-- the same transaction as terminal state. Existing receipt uniqueness applies.
-- Runtime roles must not UPDATE/DELETE receipts. No ACL changes made here.
COMMIT;
