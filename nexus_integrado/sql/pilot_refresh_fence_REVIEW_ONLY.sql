-- Review only, no provisioning/permissions/deployment authorized. Default rollback.
BEGIN;
SET LOCAL lock_timeout='2s';
SET LOCAL statement_timeout='10s';
CREATE SCHEMA nexus_pilot_refresh_v1;
CREATE TABLE nexus_pilot_refresh_v1.fences (
 lock_anchor BOOLEAN NOT NULL DEFAULT TRUE CHECK(lock_anchor IS TRUE),
 group_id BYTEA PRIMARY KEY CHECK(octet_length(group_id)=32),
 clinic_id TEXT NOT NULL, run_id TEXT NOT NULL,
 generation BIGINT NOT NULL CHECK(generation>0),
 state TEXT NOT NULL CHECK(state IN ('RUNNING','DRAINING','DRAINED','REFRESHING','UNKNOWN','CLOSED')),
 owner_nonce TEXT, maintenance_until TIMESTAMPTZ,
 authority_until TIMESTAMPTZ NOT NULL,
 read_refresh_authorized BOOLEAN NOT NULL DEFAULT FALSE,
 write_refresh_authorized BOOLEAN NOT NULL DEFAULT FALSE,
 refresh_ready_until TIMESTAMPTZ, custodian_nonce TEXT,
 FOREIGN KEY(clinic_id,run_id) REFERENCES nexus_family_pilot_window_history(clinic_id,run_id),
 CHECK ((state='RUNNING' AND owner_nonce IS NULL AND maintenance_until IS NULL)
     OR (state<>'RUNNING' AND owner_nonce IS NOT NULL AND maintenance_until IS NOT NULL)),
 CHECK (owner_nonce IS NULL OR owner_nonce ~ '^[0-9a-f]{64}$')
);
CREATE TABLE nexus_pilot_refresh_v1.operations (
 group_id BYTEA NOT NULL REFERENCES nexus_pilot_refresh_v1.fences(group_id),
 operation_id TEXT NOT NULL CHECK(operation_id ~ '^[0-9a-f]{64}$'),
 generation BIGINT NOT NULL CHECK(generation>0),
 kind TEXT NOT NULL CHECK(kind IN ('request','worker')),
 started_at TIMESTAMPTZ NOT NULL,
 PRIMARY KEY(group_id,operation_id)
);
-- No automatic stale-operation deletion or state reset; crash/unknown requires reconciliation.
-- No INSERT approval, GRANT, credential/policy mutation, or active-run replacement here.
-- Runtime row locking needs SELECT plus UPDATE(lock_anchor) ONLY; never table-wide
-- UPDATE and never UPDATE state/authority/owner/readiness. This file issues NO grants.
-- Runtime operations INSERT/DELETE must be group constrained; verify real PG ACL/RLS.
-- Private maintenance owns all fence transitions, not the web runtime.
-- Private maintenance role remains separately owned and never injected into Gunicorn.
ROLLBACK;
