-- LINK isolated schema proposal. DO NOT apply to pilot database.
-- Requires a dedicated schema/database and a reviewed migration plan.
CREATE TABLE IF NOT EXISTS link_tasks (
 task_id text PRIMARY KEY,
 priority integer NOT NULL CHECK (priority BETWEEN 0 AND 99),
 state text NOT NULL CHECK (state IN ('ready','claimed','running','succeeded','failed','blocked')),
 required_capability text NOT NULL,
 agent_id text,
 attempt bigint NOT NULL DEFAULT 0 CHECK (attempt >= 0),
 lease_until timestamptz,
 last_timestamp bigint NOT NULL DEFAULT 0 CHECK (last_timestamp >= 0),
 updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 -- Preserve the final lease identity required by the worker contract.
 -- CREATE IF NOT EXISTS does not migrate an already-created table.
 CHECK ((state IN ('claimed','running','succeeded','failed')) = (agent_id IS NOT NULL AND lease_until IS NOT NULL))
);
CREATE TABLE IF NOT EXISTS link_event_receipts (
 event_id text PRIMARY KEY,
 digest text NOT NULL,
 task_id text NOT NULL REFERENCES link_tasks(task_id),
 recorded_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX IF NOT EXISTS link_tasks_ready_idx ON link_tasks(priority,task_id) WHERE state='ready';
