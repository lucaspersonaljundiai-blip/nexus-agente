"""LINK PostgreSQL claim/recovery SQL templates. Not connected to any database.

All statements must execute inside a single transaction. Authenticated caller
must supply agent identity and authorized task scope independently.
"""
CLAIM_SQL = """
WITH candidate AS (
 SELECT task_id FROM link_tasks
 WHERE state = 'ready' AND task_id = %(task_id)s
   AND required_capability = ANY(%(capabilities)s)
 ORDER BY priority ASC, task_id ASC
 FOR UPDATE SKIP LOCKED
 LIMIT 1
)
UPDATE link_tasks AS t
SET state = 'claimed', agent_id = %(agent_id)s,
    attempt = t.attempt + 1,
    lease_until = clock_timestamp() + (%(lease_seconds)s * interval '1 second'),
    updated_at = clock_timestamp()
FROM candidate
WHERE t.task_id = candidate.task_id
RETURNING t.task_id, t.agent_id, t.attempt, t.lease_until;
"""

RECOVER_SQL = """
WITH expired AS (
 SELECT task_id FROM link_tasks
 WHERE state IN ('claimed', 'running') AND lease_until <= clock_timestamp()
 ORDER BY priority ASC, task_id ASC
 FOR UPDATE SKIP LOCKED
 LIMIT %(batch_size)s
)
UPDATE link_tasks AS t
SET state = 'ready', agent_id = NULL, lease_until = NULL,
    updated_at = clock_timestamp()
FROM expired WHERE t.task_id = expired.task_id
RETURNING t.task_id, t.attempt;
"""

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS link_tasks (
 task_id text PRIMARY KEY,
 priority integer NOT NULL CHECK (priority BETWEEN 0 AND 99),
 state text NOT NULL CHECK (state IN ('ready','claimed','running','succeeded','failed','blocked')),
 required_capability text NOT NULL,
 agent_id text,
 attempt bigint NOT NULL DEFAULT 0 CHECK (attempt >= 0),
 lease_until timestamptz,
 updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
 CHECK ((state IN ('claimed','running')) = (agent_id IS NOT NULL AND lease_until IS NOT NULL))
);
CREATE TABLE IF NOT EXISTS link_event_receipts (
 event_id text PRIMARY KEY,
 digest text NOT NULL,
 task_id text NOT NULL REFERENCES link_tasks(task_id),
 recorded_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
"""
