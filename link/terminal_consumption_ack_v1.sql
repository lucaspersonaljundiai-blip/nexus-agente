-- SPECIFICATION ONLY; never apply automatically or to the pilot DB.
-- Requires reviewed PR117 schema and PR118 terminal_result column first.
BEGIN;
ALTER TABLE link_event_receipts ADD COLUMN consumed_by text;
ALTER TABLE link_event_receipts ADD CONSTRAINT link_terminal_consumer_shape
 CHECK (consumed_by IS NULL OR (terminal_result IS NOT NULL AND
        consumed_by ~ '^[A-Za-z0-9][A-Za-z0-9_.:/-]{0,159}$'));
-- No backfill. Runtime requires separately reviewed column-only UPDATE access
-- on consumed_by, NOT UPDATE/DELETE of receipt identity/digest/result columns.
-- Authentication/scope remain host responsibilities; no roles/grants here.
COMMIT;
